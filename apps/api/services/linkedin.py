"""LinkedIn browser-bridge integration service.

The uPlay Leads backend never talks to LinkedIn directly. A Chrome/Edge extension running in the
user's logged-in browser reports conversations and executes queued actions. This module owns
identity matching, deduplication, pipeline updates, rate limits and the guard that forbids
messaging anyone outside the user's first-degree network.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from apps.api.models import (
    CompanyORM,
    LeadORM,
    LinkedInActionORM,
    LinkedInCandidateORM,
    LinkedInConversationORM,
    LinkedInMessageORM,
    LinkedInSettingsORM,
    McpApiKeyORM,
    McpKeyUsageORM,
    UserORM,
)
from apps.api.services.companies import normalize_company_name
from apps.api.services.company_service import (
    create_touch,
    link_contact_to_company,
    update_company_fields,
)
from apps.api.services.mcp_keys import (
    hash_api_token,
    key_status,
    mcp_rate_limiter,
    scopes_from_text,
)
from packages.core.models.lead import (
    ContactInfo,
    DecisionRole,
    Lead,
    LeadSource,
    LeadStage,
)
from packages.core.models.linkedin import (
    DEGREE_FIRST,
    LinkedInActionStatus,
    LinkedInActionType,
    LinkedInMessageDirection,
    canonical_linkedin_company_url,
    canonical_linkedin_profile_url,
    is_first_degree_connection,
    linkedin_profile_key,
    normalize_connection_degree,
    thread_key_from_url,
)
from packages.core.schemas.linkedin import (
    LinkedInActionResult,
    LinkedInActionCreateRequest,
    LinkedInCompanyProfileRequest,
    LinkedInConversationSync,
    LinkedInDiscoveryProfile,
    LinkedInDiscoveryRequest,
    LinkedInHeartbeatRequest,
    LinkedInProfileContactRequest,
    LinkedInSettingsUpdate,
    LinkedInSyncRequest,
)
from packages.ml.lead_scoring import auto_tag_lead, score_lead, suggest_lead_priority

STAGE_ORDER = {
    LeadStage.NEW: 0,
    LeadStage.CONTACTED: 1,
    LeadStage.QUALIFIED: 2,
    LeadStage.PROPOSAL: 3,
    LeadStage.WON: 4,
    LeadStage.LOST: 4,
}
ACTIVE_ACTION_STATUSES = {
    LinkedInActionStatus.PENDING_APPROVAL.value,
    LinkedInActionStatus.QUEUED.value,
    LinkedInActionStatus.EXECUTING.value,
}
MESSAGE_MAX_LENGTH = 3000
INVITE_NOTE_MAX_LENGTH = 300
STALE_EXECUTING_MINUTES = 15


class LinkedInError(Exception):
    """Base error mapped to an HTTP response by the routes."""

    status_code = 400

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class LinkedInNotFound(LinkedInError):
    status_code = 404


class LinkedInConflict(LinkedInError):
    status_code = 409


class LinkedInGuardError(LinkedInError):
    status_code = 422


class LinkedInRateLimitError(LinkedInError):
    status_code = 429


def _utcnow() -> datetime:
    return datetime.utcnow()


def _to_naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _value(value) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _add_tag(lead: LeadORM, tag: str) -> None:
    tags = list(lead.tags or [])
    if tag not in tags:
        lead.tags = [*tags, tag]


def _set_lead_contact_info(lead: LeadORM, **updates) -> None:
    current = {key: value for key, value in (lead.contact_info or {}).items() if value is not None}
    for key, value in updates.items():
        if value is not None:
            current[key] = value
    lead.contact_info = ContactInfo(**current).model_dump(exclude_none=True)


def _lead_degree(lead: LeadORM | None) -> str | None:
    if lead is None:
        return None
    return normalize_connection_degree((lead.contact_info or {}).get("linkedin_degree"))


def _effective_degree(
    conversation: LinkedInConversationORM | None, lead: LeadORM | None
) -> str | None:
    """Return 1st only when every known degree agrees it is a first-degree connection."""
    values: list[str] = []
    if conversation is not None:
        degree = normalize_connection_degree(conversation.connection_degree)
        if degree:
            values.append(degree)
    lead_degree = _lead_degree(lead)
    if lead_degree:
        values.append(lead_degree)
    if not values:
        return None
    non_first = next((value for value in values if value != DEGREE_FIRST), None)
    return non_first or DEGREE_FIRST


def _normalize_message_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip()


def _message_fingerprint(
    thread_key: str,
    direction: str,
    sender_name: str | None,
    text: str,
    sent_at: datetime | None,
) -> str:
    raw = "|".join(
        [
            thread_key or "",
            direction or "",
            (sender_name or "").strip().casefold(),
            _normalize_message_text(text),
            sent_at.isoformat() if sent_at else "",
        ]
    )
    return f"dom:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:40]}"


async def get_or_create_settings(db: AsyncSession, user_id: str) -> LinkedInSettingsORM:
    result = await db.execute(
        select(LinkedInSettingsORM).where(LinkedInSettingsORM.user_id == str(user_id))
    )
    settings = result.scalar_one_or_none()
    if settings is not None:
        return settings
    now = _utcnow()
    values = {
        "id": uuid4(),
        "user_id": str(user_id),
        "enabled": True,
        "auto_send": False,
        "auto_qualify_on_reply": False,
        "auto_create_leads": False,
        "only_network": True,
        "daily_message_limit": 20,
        "daily_invite_limit": 10,
        "min_interval_seconds": 180,
        "created_at": now,
        "updated_at": now,
    }
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "sqlite":
        # The dashboard requests status, settings and conversations in parallel; the
        # first visit for a user must not race on the unique user_id constraint.
        statement = insert(LinkedInSettingsORM).values(**values).prefix_with("OR IGNORE")
        await db.execute(statement)
    else:
        try:
            async with db.begin_nested():
                db.add(LinkedInSettingsORM(**values))
                await db.flush()
        except IntegrityError:
            pass
    result = await db.execute(
        select(LinkedInSettingsORM).where(LinkedInSettingsORM.user_id == str(user_id))
    )
    created = result.scalar_one_or_none()
    if created is None:
        raise LinkedInError("Não foi possível carregar as configurações do LinkedIn.")
    return created


def serialize_settings(settings: LinkedInSettingsORM) -> dict:
    return {
        "enabled": bool(settings.enabled),
        "auto_send": bool(settings.auto_send),
        "auto_qualify_on_reply": bool(settings.auto_qualify_on_reply),
        "auto_create_leads": bool(settings.auto_create_leads),
        "only_network": bool(settings.only_network),
        "daily_message_limit": settings.daily_message_limit,
        "daily_invite_limit": settings.daily_invite_limit,
        "min_interval_seconds": settings.min_interval_seconds,
        "extension_version": settings.extension_version,
        "browser": settings.browser,
        "last_seen_at": _iso(settings.last_seen_at),
    }


async def update_settings(
    db: AsyncSession, user_id: str, payload: LinkedInSettingsUpdate
) -> LinkedInSettingsORM:
    settings = await get_or_create_settings(db, user_id)
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if value is not None:
            setattr(settings, field, value)
    settings.updated_at = _utcnow()
    await db.flush()
    return settings


async def heartbeat(db: AsyncSession, user: UserORM, payload: LinkedInHeartbeatRequest) -> dict:
    settings = await get_or_create_settings(db, user.id)
    now = _utcnow()
    settings.last_seen_at = now
    if payload.extension_version:
        settings.extension_version = payload.extension_version.strip()
    if payload.browser:
        settings.browser = payload.browser.strip()[:120]
    settings.updated_at = now
    await db.flush()
    return {
        "server_time": now.isoformat(),
        "enabled": bool(settings.enabled),
        "settings": serialize_settings(settings),
    }


async def _find_lead_by_linkedin(db: AsyncSession, url: str | None) -> LeadORM | None:
    key = linkedin_profile_key(url)
    if not key:
        return None
    result = await db.execute(
        select(LeadORM)
        .where(func.lower(LeadORM.contact_info["linkedin"].as_string()) == key)
        .order_by(LeadORM.created_at)
        .limit(1)
    )
    lead = result.scalar_one_or_none()
    if lead is not None:
        return lead
    # Existing imports may store trailing slashes, query strings or fragments; compare
    # canonical profile keys for those rows instead of requiring an exact string match.
    rows = await db.execute(
        select(LeadORM)
        .where(LeadORM.contact_info["linkedin"].as_string().isnot(None))
        .order_by(LeadORM.created_at)
    )
    for candidate in rows.scalars().all():
        if linkedin_profile_key((candidate.contact_info or {}).get("linkedin")) == key:
            return candidate
    return None


async def _create_lead_record(
    db: AsyncSession,
    *,
    user: UserORM,
    name: str,
    linkedin_url: str | None,
    degree: str | None = None,
    company_name: str | None = None,
    headline: str | None = None,
    location: str | None = None,
    tags: list[str] | None = None,
    owner: str | None = None,
) -> LeadORM:
    contact_info = ContactInfo(
        linkedin=linkedin_url,
        linkedin_degree=degree,
        company=company_name,
        title=headline,
        city=location,
    )
    temp_lead = Lead(
        name=name,
        source=LeadSource.LINKEDIN,
        stage=LeadStage.NEW,
        contact_info=contact_info,
        tags=list(tags or []),
    )
    score = score_lead(temp_lead)
    temp_lead.score = score
    all_tags = list(dict.fromkeys([*(tags or []), *auto_tag_lead(temp_lead)]))
    now = _utcnow()
    lead = LeadORM(
        name=name.strip()[:200],
        source=LeadSource.LINKEDIN,
        stage=LeadStage.NEW,
        priority=suggest_lead_priority(temp_lead),
        score=score,
        decision_role=DecisionRole.OTHER.value,
        contact_info=contact_info.model_dump(exclude_none=True),
        tags=all_tags,
        owner=owner if owner is not None else user.username,
        created_at=now,
        updated_at=now,
    )
    await link_contact_to_company(
        db,
        lead,
        company_name,
        defaults={
            "stage": LeadStage.NEW,
            "owner": lead.owner,
            "city": location,
        },
        validate_owner=False,
    )
    db.add(lead)
    await db.flush()
    return lead


async def _apply_degree(
    db: AsyncSession,
    *,
    lead: LeadORM | None,
    conversation: LinkedInConversationORM | None,
    degree: str | None,
    now: datetime,
) -> str | None:
    normalized = normalize_connection_degree(degree)
    if not normalized:
        return None
    if conversation is not None:
        conversation.connection_degree = normalized
        conversation.updated_at = now
    if lead is not None:
        info = dict(lead.contact_info or {})
        previous = normalize_connection_degree(info.get("linkedin_degree"))
        updates: dict = {"linkedin_degree": normalized}
        if normalized == DEGREE_FIRST and previous != DEGREE_FIRST:
            updates["linkedin_connected_at"] = now.date().isoformat()
            _add_tag(lead, "conexao-aceita")
        _set_lead_contact_info(lead, **updates)
        lead.updated_at = now
    return normalized


async def _advance_stage(
    db: AsyncSession, lead: LeadORM, target: LeadStage | None, now: datetime
) -> bool:
    if target is None:
        return False
    current = lead.stage or LeadStage.NEW
    if current in {LeadStage.WON, LeadStage.LOST, LeadStage.PROPOSAL}:
        return False
    if target not in {LeadStage.CONTACTED, LeadStage.QUALIFIED}:
        return False
    if target == LeadStage.QUALIFIED and current != LeadStage.CONTACTED:
        return False
    if STAGE_ORDER.get(target, 0) <= STAGE_ORDER.get(current, 0):
        return False
    if lead.company_id is not None:
        company = await db.get(CompanyORM, lead.company_id)
        if company is not None and company.archived_at is None:
            await update_company_fields(db, company, {"stage": target})
        else:
            lead.stage = target
    else:
        lead.stage = target
    if target == LeadStage.CONTACTED and not lead.contacted_at:
        lead.contacted_at = now
    lead.updated_at = now
    return lead.stage == target


async def _message_looks_duplicate(
    db: AsyncSession,
    *,
    conversation_id,
    direction: str,
    text: str,
    sent_at: datetime,
) -> bool:
    window = timedelta(minutes=2)
    result = await db.execute(
        select(LinkedInMessageORM.id)
        .where(
            LinkedInMessageORM.conversation_id == conversation_id,
            LinkedInMessageORM.direction == direction,
            LinkedInMessageORM.text == text,
            LinkedInMessageORM.sent_at >= sent_at - window,
            LinkedInMessageORM.sent_at <= sent_at + window,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _mark_conversation_messages_history(db: AsyncSession, conversation_id) -> None:
    await db.execute(
        update(LinkedInMessageORM)
        .where(LinkedInMessageORM.conversation_id == conversation_id)
        .values(is_history=True)
    )


async def _store_message(
    db: AsyncSession,
    *,
    user: UserORM,
    settings: LinkedInSettingsORM,
    conversation: LinkedInConversationORM,
    lead: LeadORM | None,
    direction: LinkedInMessageDirection,
    text: str,
    sent_at: datetime | None,
    external_id: str | None,
    sender_name: str | None,
    sender_linkedin_url: str | None,
    now: datetime,
    is_history: bool = False,
) -> tuple[bool, dict | None]:
    """Persist a message, its CRM touch and the pipeline transition (idempotent)."""
    text = (text or "").strip()
    if not text:
        return False, None
    provided_sent_at = _to_naive_utc(sent_at)
    sent_at = provided_sent_at or now
    raw_external_id = (external_id or "").strip()
    external_id = raw_external_id or _message_fingerprint(
        conversation.thread_key, direction.value, sender_name, text, provided_sent_at
    )
    existing = await db.execute(
        select(LinkedInMessageORM.id)
        .where(
            LinkedInMessageORM.conversation_id == conversation.id,
            LinkedInMessageORM.external_id == external_id,
        )
        .limit(1)
    )
    if existing.scalar_one_or_none() is not None:
        return False, None
    # Fallback only for unstable DOM-derived ids; stable LinkedIn/external ids and
    # action completions must be able to store intentionally repeated texts.
    dom_fallback = not raw_external_id or raw_external_id.lower().startswith("dom")
    if dom_fallback and await _message_looks_duplicate(
        db,
        conversation_id=conversation.id,
        direction=direction.value,
        text=text,
        sent_at=sent_at,
    ):
        return False, None

    message = LinkedInMessageORM(
        conversation_id=conversation.id,
        external_id=external_id[:255],
        direction=direction.value,
        sender_name=(sender_name or "").strip()[:200] or None,
        sender_linkedin_url=sender_linkedin_url,
        text=text,
        sent_at=sent_at,
        is_history=is_history,
        created_at=now,
    )
    db.add(message)
    await db.flush()

    if conversation.last_message_at is None or sent_at >= conversation.last_message_at:
        conversation.last_message_at = sent_at
        conversation.last_message_preview = text[:500]
    conversation.updated_at = now

    stage_change = None
    if lead is not None and not is_history:
        is_inbound = direction == LinkedInMessageDirection.INBOUND
        author = (
            (sender_name or "").strip()
            or (conversation.participant_name or "").strip()
            or (user.username if not is_inbound else "LinkedIn")
        )
        await create_touch(
            db,
            company_id=lead.company_id,
            contact_id=lead.id,
            channel="linkedin",
            date=sent_at.date().isoformat(),
            summary=(
                "Mensagem recebida via LinkedIn" if is_inbound else "Mensagem enviada via LinkedIn"
            ),
            text=text,
            author=author,
        )
        old_stage = lead.stage
        if is_inbound:
            _add_tag(lead, "respondeu")
            if settings.auto_qualify_on_reply and lead.stage == LeadStage.CONTACTED:
                target = LeadStage.QUALIFIED
            else:
                target = LeadStage.CONTACTED
        else:
            target = LeadStage.CONTACTED
        if await _advance_stage(db, lead, target, now):
            stage_change = {
                "lead_id": str(lead.id),
                "old_stage": _value(old_stage),
                "new_stage": _value(lead.stage),
            }
        lead.updated_at = now
    return True, stage_change


def _merge_stage_changes(changes: dict[str, dict], change: dict | None) -> None:
    if not change:
        return
    existing = changes.get(change["lead_id"])
    if existing:
        changes[change["lead_id"]] = {
            "lead_id": change["lead_id"],
            "old_stage": existing["old_stage"],
            "new_stage": change["new_stage"],
        }
    else:
        changes[change["lead_id"]] = change


def _thread_key_for(payload: LinkedInConversationSync, participant_url: str | None) -> str:
    thread_key = (payload.thread_key or "").strip() or thread_key_from_url(payload.thread_url)
    if not thread_key and participant_url:
        thread_key = f"participant:{linkedin_profile_key(participant_url)}"
    if not thread_key:
        raw = (payload.participant_name or "").strip().casefold() or "sem-identificador"
        thread_key = f"unknown:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"
    return thread_key[:255]


async def _find_conversation(
    db: AsyncSession,
    user_id: str,
    thread_key: str,
    participant_url: str | None,
) -> LinkedInConversationORM | None:
    result = await db.execute(
        select(LinkedInConversationORM).where(
            LinkedInConversationORM.user_id == str(user_id),
            LinkedInConversationORM.thread_key == thread_key,
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is not None or not participant_url:
        return conversation
    key = linkedin_profile_key(participant_url)
    result = await db.execute(
        select(LinkedInConversationORM)
        .where(
            LinkedInConversationORM.user_id == str(user_id),
            func.lower(LinkedInConversationORM.participant_linkedin_url) == key,
        )
        .order_by(LinkedInConversationORM.updated_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _ingest_conversation(
    db: AsyncSession,
    *,
    user: UserORM,
    settings: LinkedInSettingsORM,
    payload: LinkedInConversationSync,
    now: datetime,
) -> dict:
    stats = {
        "conversations_created": 0,
        "conversations_updated": 0,
        "messages_created": 0,
        "messages_skipped": 0,
        "leads_created": 0,
        "leads_linked": 0,
        "touches_created": 0,
    }
    participant_url = canonical_linkedin_profile_url(payload.participant_linkedin_url)
    thread_key = _thread_key_for(payload, participant_url)
    clean_name = _clean_profile_name(payload.participant_name)
    conversation = await _find_conversation(db, user.id, thread_key, participant_url)
    lead = (
        await db.get(LeadORM, conversation.lead_id)
        if conversation is not None and conversation.lead_id
        else None
    )
    if lead is None and participant_url:
        lead = await _find_lead_by_linkedin(db, participant_url)
    was_created = conversation is None
    baseline_created = False
    if conversation is None:
        conversation = LinkedInConversationORM(
            user_id=str(user.id),
            thread_key=thread_key,
            created_at=now,
            updated_at=now,
        )
        if lead is not None:
            conversation.lead_id = lead.id
            stats["leads_linked"] += 1
            baseline_created = True
        db.add(conversation)
        await db.flush()
        stats["conversations_created"] += 1
    else:
        stats["conversations_updated"] += 1
        if lead is not None and conversation.lead_id is None:
            conversation.lead_id = lead.id
            stats["leads_linked"] += 1
            baseline_created = True

    if not was_created and thread_key != conversation.thread_key:
        existing_key = await db.execute(
            select(LinkedInConversationORM.id).where(
                LinkedInConversationORM.user_id == str(user.id),
                LinkedInConversationORM.thread_key == thread_key,
            )
        )
        if existing_key.scalar_one_or_none() is None and conversation.thread_key.startswith(
            ("participant:", "lead:", "unknown:")
        ):
            conversation.thread_key = thread_key

    if clean_name:
        conversation.participant_name = clean_name
    if participant_url:
        conversation.participant_linkedin_url = participant_url
    if payload.thread_url:
        conversation.thread_url = payload.thread_url.strip()[:500]
    if payload.connection_degree:
        conversation.connection_degree = normalize_connection_degree(payload.connection_degree)
    if payload.unread_count is not None:
        conversation.unread_count = payload.unread_count
    conversation.updated_at = now

    if lead is None and participant_url and clean_name:
        degree = _effective_degree(conversation, None)
        can_create = is_first_degree_connection(degree) or not settings.only_network
        if settings.auto_create_leads and can_create:
            lead = await _create_lead_record(
                db,
                user=user,
                name=clean_name,
                linkedin_url=participant_url,
                degree=degree,
                tags=["linkedin"],
            )
            conversation.lead_id = lead.id
            stats["leads_created"] += 1
            baseline_created = True

    if baseline_created:
        # When a lead is linked/created for an existing thread, treat already stored
        # messages as history so they never generate retroactive touches or stage moves.
        await _mark_conversation_messages_history(db, conversation.id)

    if lead is not None:
        cleaned_lead_name = _clean_profile_name(lead.name)
        if cleaned_lead_name and cleaned_lead_name != lead.name:
            lead.name = cleaned_lead_name
        updates: dict = {}
        info = lead.contact_info or {}
        if participant_url and not info.get("linkedin"):
            updates["linkedin"] = participant_url
        if conversation.connection_degree:
            previous = normalize_connection_degree(info.get("linkedin_degree"))
            if previous != conversation.connection_degree:
                updates["linkedin_degree"] = conversation.connection_degree
                if conversation.connection_degree == DEGREE_FIRST and previous != DEGREE_FIRST:
                    updates["linkedin_connected_at"] = now.date().isoformat()
                    _add_tag(lead, "conexao-aceita")
        elif info.get("linkedin_degree"):
            conversation.connection_degree = normalize_connection_degree(
                info.get("linkedin_degree")
            )
        if updates:
            _set_lead_contact_info(lead, **updates)
            lead.updated_at = now

    effective_degree = _effective_degree(conversation, lead)
    if settings.only_network and effective_degree and effective_degree != DEGREE_FIRST:
        # Reading is restricted to the network: keep the thread row for audit, but do not
        # ingest messages/touches from known non-first-degree conversations.
        stats["messages_skipped"] += len(payload.messages)
        return {**stats, "_stage_changes": []}

    live_message_index = None
    if baseline_created and payload.messages:
        # Keep at most the newest message of the snapshot as live; older messages are
        # baseline history and must not flood the CRM with touches.
        best_key = None
        for index, message in enumerate(payload.messages):
            sent_at = _to_naive_utc(message.sent_at) or now
            key = (sent_at, index)
            if best_key is None or key > best_key:
                best_key = key
                live_message_index = index

    stage_changes: dict[str, dict] = {}
    for index, message in enumerate(payload.messages):
        is_history = baseline_created and index != live_message_index
        created, stage_change = await _store_message(
            db,
            user=user,
            settings=settings,
            conversation=conversation,
            lead=lead,
            direction=message.direction,
            text=message.text,
            sent_at=message.sent_at,
            external_id=message.external_id,
            sender_name=message.sender_name,
            sender_linkedin_url=message.sender_linkedin_url,
            now=now,
            is_history=is_history,
        )
        if created:
            stats["messages_created"] += 1
            if lead is not None and not is_history:
                stats["touches_created"] += 1
            _merge_stage_changes(stage_changes, stage_change)
        else:
            stats["messages_skipped"] += 1

    return {**stats, "_stage_changes": list(stage_changes.values())}


async def sync_conversations(db: AsyncSession, user: UserORM, payload: LinkedInSyncRequest) -> dict:
    settings = await get_or_create_settings(db, user.id)
    now = _utcnow()
    totals = {
        "conversations_created": 0,
        "conversations_updated": 0,
        "messages_created": 0,
        "messages_skipped": 0,
        "leads_created": 0,
        "leads_linked": 0,
        "touches_created": 0,
    }
    stage_changes: dict[str, dict] = {}
    for conversation in payload.conversations:
        result = await _ingest_conversation(
            db, user=user, settings=settings, payload=conversation, now=now
        )
        for key in totals:
            totals[key] += int(result.get(key, 0))
        for change in result.get("_stage_changes", []):
            _merge_stage_changes(stage_changes, change)
    return {**totals, "_stage_changes": list(stage_changes.values())}


def serialize_message(message: LinkedInMessageORM) -> dict:
    return {
        "id": str(message.id),
        "external_id": message.external_id,
        "direction": message.direction,
        "sender_name": message.sender_name,
        "sender_linkedin_url": message.sender_linkedin_url,
        "text": message.text,
        "sent_at": _iso(message.sent_at),
        "is_history": bool(message.is_history),
        "created_at": _iso(message.created_at),
    }


def serialize_conversation(
    conversation: LinkedInConversationORM,
    *,
    lead: LeadORM | None = None,
    include_messages: bool = False,
) -> dict:
    degree = _effective_degree(conversation, lead)
    data = {
        "id": str(conversation.id),
        "thread_key": conversation.thread_key,
        "thread_url": conversation.thread_url,
        "participant_name": _clean_profile_name(conversation.participant_name) or "",
        "participant_linkedin_url": conversation.participant_linkedin_url,
        "connection_degree": degree,
        "is_network": degree == DEGREE_FIRST,
        "unread_count": conversation.unread_count or 0,
        "last_message_at": _iso(conversation.last_message_at),
        "last_message_preview": conversation.last_message_preview,
        "lead_id": str(conversation.lead_id) if conversation.lead_id else None,
        "lead_name": lead.name if lead else None,
        "lead_stage": _value(lead.stage) if lead else None,
        "messages": [],
    }
    if include_messages:
        data["messages"] = [serialize_message(message) for message in conversation.messages or []]
    return data


async def list_conversations(
    db: AsyncSession,
    user: UserORM,
    *,
    limit: int = 100,
    only_network: bool | None = None,
) -> list[dict]:
    settings = await get_or_create_settings(db, user.id)
    result = await db.execute(
        select(LinkedInConversationORM)
        .where(
            LinkedInConversationORM.user_id == str(user.id),
            LinkedInConversationORM.thread_key != "thread:new",
        )
        .order_by(
            LinkedInConversationORM.last_message_at.desc().nullslast(),
            LinkedInConversationORM.updated_at.desc(),
        )
        .limit(max(1, min(limit, 500)))
    )
    conversations = result.scalars().all()
    lead_ids = [conversation.lead_id for conversation in conversations if conversation.lead_id]
    leads: dict = {}
    if lead_ids:
        lead_result = await db.execute(select(LeadORM).where(LeadORM.id.in_(lead_ids)))
        leads = {lead.id: lead for lead in lead_result.scalars().all()}
    effective_filter = settings.only_network if only_network is None else only_network
    items = []
    for conversation in conversations:
        lead = leads.get(conversation.lead_id)
        item = serialize_conversation(conversation, lead=lead)
        if effective_filter and not item["is_network"]:
            continue
        items.append(item)
    return items


async def get_conversation(
    db: AsyncSession, user: UserORM, conversation_id: UUID
) -> LinkedInConversationORM:
    result = await db.execute(
        select(LinkedInConversationORM)
        .options(selectinload(LinkedInConversationORM.messages))
        .where(
            LinkedInConversationORM.id == conversation_id,
            LinkedInConversationORM.user_id == str(user.id),
        )
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise LinkedInNotFound("Conversa não encontrada.")
    return conversation


async def import_conversation(db: AsyncSession, user: UserORM, conversation_id: UUID) -> LeadORM:
    """Create or link a CRM lead for a synced conversation participant."""
    conversation = await get_conversation(db, user, conversation_id)
    if conversation.lead_id:
        lead = await db.get(LeadORM, conversation.lead_id)
        if lead is not None:
            return lead
    if conversation.participant_linkedin_url:
        lead = await _find_lead_by_linkedin(db, conversation.participant_linkedin_url)
        if lead is not None:
            conversation.lead_id = lead.id
            conversation.updated_at = _utcnow()
            await _mark_conversation_messages_history(db, conversation.id)
            await db.flush()
            return lead
    if not conversation.participant_name:
        raise LinkedInGuardError("A conversa não possui nome de participante para criar um lead.")
    lead = await _create_lead_record(
        db,
        user=user,
        name=conversation.participant_name,
        linkedin_url=conversation.participant_linkedin_url,
        degree=_effective_degree(conversation, None),
        tags=["linkedin"],
    )
    conversation.lead_id = lead.id
    conversation.updated_at = _utcnow()
    await _mark_conversation_messages_history(db, conversation.id)
    await db.flush()
    return lead


async def _create_or_get_placeholder_conversation(
    db: AsyncSession,
    *,
    user: UserORM,
    lead: LeadORM,
    profile_url: str | None,
    now: datetime,
) -> LinkedInConversationORM:
    result = await db.execute(
        select(LinkedInConversationORM)
        .where(
            LinkedInConversationORM.user_id == str(user.id),
            LinkedInConversationORM.lead_id == lead.id,
        )
        .order_by(LinkedInConversationORM.updated_at.desc())
        .limit(1)
    )
    conversation = result.scalar_one_or_none()
    if conversation is not None:
        return conversation
    participant_url = canonical_linkedin_profile_url(profile_url)
    key = linkedin_profile_key(participant_url) if participant_url else None
    thread_key = f"participant:{key}" if key else f"lead:{lead.id}"
    existing = await _find_conversation(db, user.id, thread_key, participant_url)
    if existing is not None:
        existing.lead_id = lead.id
        return existing
    conversation = LinkedInConversationORM(
        user_id=str(user.id),
        thread_key=thread_key[:255],
        participant_name=lead.name,
        participant_linkedin_url=participant_url,
        connection_degree=_lead_degree(lead),
        lead_id=lead.id,
        created_at=now,
        updated_at=now,
    )
    db.add(conversation)
    await db.flush()
    return conversation


def serialize_action(action: LinkedInActionORM) -> dict:
    return {
        "id": str(action.id),
        "action_type": action.action_type,
        "status": action.status,
        "lead_id": str(action.lead_id) if action.lead_id else None,
        "conversation_id": str(action.conversation_id) if action.conversation_id else None,
        "payload": action.payload or {},
        "result": action.result,
        "guard_reason": action.guard_reason,
        "attempts": action.attempts or 0,
        "scheduled_at": _iso(action.scheduled_at),
        "executed_at": _iso(action.executed_at),
        "created_at": _iso(action.created_at),
        "updated_at": _iso(action.updated_at),
    }


async def _get_owned_action(db: AsyncSession, user: UserORM, action_id: UUID) -> LinkedInActionORM:
    action = await db.get(LinkedInActionORM, action_id)
    if action is None or str(action.user_id) != str(user.id):
        raise LinkedInNotFound("Ação não encontrada.")
    return action


async def _count_actions_since(
    db: AsyncSession,
    user_id: str,
    action_type: str,
    since: datetime,
    *,
    statuses: set[str] | None = None,
) -> int:
    query = (
        select(func.count())
        .select_from(LinkedInActionORM)
        .where(
            LinkedInActionORM.user_id == str(user_id),
            LinkedInActionORM.action_type == action_type,
            LinkedInActionORM.created_at >= since,
        )
    )
    if statuses is not None:
        query = query.where(LinkedInActionORM.status.in_(statuses))
    result = await db.execute(query)
    return int(result.scalar_one() or 0)


async def _count_actions_executed_since(
    db: AsyncSession, user_id: str, action_type: str, since: datetime
) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(LinkedInActionORM)
        .where(
            LinkedInActionORM.user_id == str(user_id),
            LinkedInActionORM.action_type == action_type,
            LinkedInActionORM.executed_at >= since,
            LinkedInActionORM.status.in_(
                {
                    LinkedInActionStatus.DONE.value,
                    LinkedInActionStatus.EXECUTING.value,
                }
            ),
        )
    )
    return int(result.scalar_one() or 0)


async def _has_active_action(
    db: AsyncSession, user_id: str, action_type: str, *, lead_id=None, conversation_id=None
) -> bool:
    query = select(LinkedInActionORM.id).where(
        LinkedInActionORM.user_id == str(user_id),
        LinkedInActionORM.action_type == action_type,
        LinkedInActionORM.status.in_(ACTIVE_ACTION_STATUSES),
    )
    if conversation_id is not None:
        query = query.where(LinkedInActionORM.conversation_id == conversation_id)
    elif lead_id is not None:
        query = query.where(LinkedInActionORM.lead_id == lead_id)
    result = await db.execute(query.limit(1))
    return result.scalar_one_or_none() is not None


async def _recent_messages_match(
    db: AsyncSession,
    user_id: str,
    *,
    lead_id=None,
    conversation_id=None,
    action_type: str,
    message_text: str | None = None,
    note: str | None = None,
) -> bool:
    query = (
        select(LinkedInActionORM)
        .where(
            LinkedInActionORM.user_id == str(user_id),
            LinkedInActionORM.action_type == action_type,
            LinkedInActionORM.status.in_(ACTIVE_ACTION_STATUSES),
        )
        .order_by(LinkedInActionORM.created_at.desc())
        .limit(50)
    )
    result = await db.execute(query)
    for action in result.scalars().all():
        if conversation_id is not None and action.conversation_id == conversation_id:
            values = action.payload or {}
            if message_text is not None and (values.get("message") or "") == message_text:
                return True
            if note is not None and (values.get("note") or "") == (note or ""):
                return True
        elif lead_id is not None and action.lead_id == lead_id:
            values = action.payload or {}
            if message_text is not None and (values.get("message") or "") == message_text:
                return True
            if note is not None and (values.get("note") or "") == (note or ""):
                return True
    return False


async def create_action(
    db: AsyncSession, user: UserORM, payload: LinkedInActionCreateRequest
) -> LinkedInActionORM:
    if payload.idempotency_key:
        result = await db.execute(
            select(LinkedInActionORM).where(
                LinkedInActionORM.user_id == str(user.id),
                LinkedInActionORM.idempotency_key == payload.idempotency_key,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            return existing

    settings = await get_or_create_settings(db, user.id)
    now = _utcnow()
    action_type = payload.action_type.value
    if action_type in {LinkedInActionType.MESSAGE.value, LinkedInActionType.INVITE.value}:
        if not settings.enabled:
            raise LinkedInConflict("Integração LinkedIn pausada.")

    action_data: dict = {
        "action_type": action_type,
        "user_id": str(user.id),
        "scheduled_at": now,
        "created_at": now,
        "updated_at": now,
    }
    lead: LeadORM | None = None
    conversation: LinkedInConversationORM | None = None

    if action_type == LinkedInActionType.MESSAGE.value:
        message = (payload.message or "").strip()
        if not message:
            raise LinkedInGuardError("Informe o texto da mensagem.")
        if len(message) > MESSAGE_MAX_LENGTH:
            raise LinkedInGuardError(
                f"A mensagem deve ter no máximo {MESSAGE_MAX_LENGTH} caracteres."
            )
        if payload.conversation_id is not None:
            conversation = await get_conversation(db, user, payload.conversation_id)
            lead = await db.get(LeadORM, conversation.lead_id) if conversation.lead_id else None
        if lead is None and payload.lead_id is not None:
            lead = await db.get(LeadORM, payload.lead_id)
            if lead is None:
                raise LinkedInNotFound("Lead não encontrado.")
        if conversation is None and lead is not None:
            conversation = await _create_or_get_placeholder_conversation(
                db,
                user=user,
                lead=lead,
                profile_url=(lead.contact_info or {}).get("linkedin"),
                now=now,
            )
        if conversation is None and lead is None:
            raise LinkedInGuardError("Informe o lead ou a conversa de destino.")
        if lead is None and conversation is not None:
            lead = await db.get(LeadORM, conversation.lead_id) if conversation.lead_id else None
            if lead is None and conversation.participant_linkedin_url:
                lead = await _find_lead_by_linkedin(db, conversation.participant_linkedin_url)
                if lead is not None:
                    conversation.lead_id = lead.id
        if lead is None and conversation is not None and conversation.participant_name:
            degree = _effective_degree(conversation, None)
            if is_first_degree_connection(degree) or not settings.only_network:
                lead = await _create_lead_record(
                    db,
                    user=user,
                    name=conversation.participant_name,
                    linkedin_url=conversation.participant_linkedin_url,
                    degree=degree,
                    tags=["linkedin"],
                )
                conversation.lead_id = lead.id
        if lead is None:
            raise LinkedInGuardError(
                "Crie ou vincule um lead para esta conversa antes de enviar mensagens."
            )
        degree = _effective_degree(conversation, lead)
        if degree != DEGREE_FIRST:
            raise LinkedInGuardError(
                "Envio bloqueado: o destinatário não está confirmado como conexão de 1º grau."
            )
        profile_url = (lead.contact_info or {}).get("linkedin") or (
            conversation.participant_linkedin_url if conversation else None
        )
        if not profile_url:
            raise LinkedInGuardError("O lead não possui URL de perfil do LinkedIn.")
        if await _recent_messages_match(
            db,
            str(user.id),
            lead_id=lead.id,
            conversation_id=conversation.id,
            action_type=action_type,
            message_text=message,
        ):
            raise LinkedInConflict("Já existe uma mensagem igual pendente para este lead.")
        action_data.update(
            {
                "lead_id": lead.id,
                "conversation_id": conversation.id,
                "payload": {
                    "lead_name": lead.name,
                    "profile_url": profile_url,
                    "conversation_id": str(conversation.id),
                    "thread_url": conversation.thread_url,
                    "participant_name": conversation.participant_name,
                    "message": message,
                    "idempotency_key": payload.idempotency_key,
                },
            }
        )
        limit = settings.daily_message_limit
    elif action_type == LinkedInActionType.INVITE.value:
        note = (payload.note or "").strip()
        if len(note) > INVITE_NOTE_MAX_LENGTH:
            raise LinkedInGuardError(
                f"A nota do convite deve ter no máximo {INVITE_NOTE_MAX_LENGTH} caracteres."
            )
        if payload.lead_id is None:
            raise LinkedInGuardError("Informe o lead para enviar o convite.")
        lead = await db.get(LeadORM, payload.lead_id)
        if lead is None:
            raise LinkedInNotFound("Lead não encontrado.")
        if _lead_degree(lead) == DEGREE_FIRST:
            raise LinkedInGuardError("Este lead já é uma conexão de 1º grau.")
        profile_url = (lead.contact_info or {}).get("linkedin")
        if not profile_url:
            raise LinkedInGuardError("O lead não possui URL de perfil do LinkedIn.")
        if await _has_active_action(db, str(user.id), action_type, lead_id=lead.id):
            raise LinkedInConflict("Já existe um convite pendente para este lead.")
        action_data.update(
            {
                "lead_id": lead.id,
                "payload": {
                    "lead_name": lead.name,
                    "profile_url": profile_url,
                    "note": note,
                    "idempotency_key": payload.idempotency_key,
                },
            }
        )
        limit = settings.daily_invite_limit
    elif action_type == LinkedInActionType.VERIFY.value:
        if payload.lead_id is None:
            raise LinkedInGuardError("Informe o lead para verificar o grau de conexão.")
        lead = await db.get(LeadORM, payload.lead_id)
        if lead is None:
            raise LinkedInNotFound("Lead não encontrado.")
        profile_url = (lead.contact_info or {}).get("linkedin")
        if not profile_url:
            raise LinkedInGuardError("O lead não possui URL de perfil do LinkedIn.")
        action_data.update(
            {
                "lead_id": lead.id,
                "payload": {
                    "lead_name": lead.name,
                    "profile_url": profile_url,
                    "idempotency_key": payload.idempotency_key,
                },
            }
        )
        limit = None
    else:  # pragma: no cover - enum validation guards this
        raise LinkedInGuardError("Tipo de ação inválido.")

    if limit is not None:
        recent = await _count_actions_since(
            db,
            str(user.id),
            action_type,
            now - timedelta(hours=24),
            statuses={
                LinkedInActionStatus.PENDING_APPROVAL.value,
                LinkedInActionStatus.QUEUED.value,
                LinkedInActionStatus.EXECUTING.value,
                LinkedInActionStatus.DONE.value,
            },
        )
        if recent >= limit:
            raise LinkedInRateLimitError(
                f"Limite diário de {limit} ações do tipo {action_type} atingido."
            )

    if action_type == LinkedInActionType.VERIFY.value:
        status = LinkedInActionStatus.QUEUED.value
    elif payload.auto_approve or settings.auto_send:
        status = LinkedInActionStatus.QUEUED.value
    else:
        status = LinkedInActionStatus.PENDING_APPROVAL.value

    action = LinkedInActionORM(
        status=status,
        idempotency_key=payload.idempotency_key,
        **action_data,
    )
    db.add(action)
    await db.flush()
    return action


async def approve_action(db: AsyncSession, user: UserORM, action_id: UUID) -> LinkedInActionORM:
    action = await _get_owned_action(db, user, action_id)
    if action.status != LinkedInActionStatus.PENDING_APPROVAL.value:
        raise LinkedInConflict("A ação não está aguardando aprovação.")
    action.status = LinkedInActionStatus.QUEUED.value
    action.updated_at = _utcnow()
    await db.flush()
    return action


async def cancel_action(db: AsyncSession, user: UserORM, action_id: UUID) -> LinkedInActionORM:
    action = await _get_owned_action(db, user, action_id)
    if action.status not in {
        LinkedInActionStatus.PENDING_APPROVAL.value,
        LinkedInActionStatus.QUEUED.value,
    }:
        raise LinkedInConflict("Somente ações pendentes ou na fila podem ser canceladas.")
    action.status = LinkedInActionStatus.CANCELLED.value
    action.updated_at = _utcnow()
    await db.flush()
    return action


async def claim_action(db: AsyncSession, user: UserORM, action_id: UUID) -> LinkedInActionORM:
    action = await _get_owned_action(db, user, action_id)
    settings = await get_or_create_settings(db, user.id)
    now = _utcnow()
    if not settings.enabled:
        raise LinkedInConflict("Integração LinkedIn pausada.")
    if action.status != LinkedInActionStatus.QUEUED.value:
        raise LinkedInConflict("A ação não está na fila.")
    stale_cutoff = now - timedelta(minutes=STALE_EXECUTING_MINUTES)
    executing = await db.execute(
        select(LinkedInActionORM).where(
            LinkedInActionORM.user_id == str(user.id),
            LinkedInActionORM.status == LinkedInActionStatus.EXECUTING.value,
        )
    )
    for other in executing.scalars().all():
        if other.id == action.id:
            continue
        if other.updated_at and other.updated_at < stale_cutoff:
            other.status = LinkedInActionStatus.QUEUED.value
            other.updated_at = now
        else:
            raise LinkedInConflict("Já existe uma ação em execução.")
    if action.action_type != LinkedInActionType.VERIFY.value:
        last_done = await db.execute(
            select(func.max(LinkedInActionORM.executed_at)).where(
                LinkedInActionORM.user_id == str(user.id),
                LinkedInActionORM.action_type.in_(
                    [LinkedInActionType.MESSAGE.value, LinkedInActionType.INVITE.value]
                ),
                LinkedInActionORM.status == LinkedInActionStatus.DONE.value,
            )
        )
        last_executed = last_done.scalar_one_or_none()
        if last_executed and (now - last_executed).total_seconds() < settings.min_interval_seconds:
            wait = int(settings.min_interval_seconds - (now - last_executed).total_seconds())
            raise LinkedInRateLimitError(f"Aguarde {max(wait, 1)} segundos entre ações.")
        limit = (
            settings.daily_message_limit
            if action.action_type == LinkedInActionType.MESSAGE.value
            else settings.daily_invite_limit
        )
        executed_today = await _count_actions_executed_since(
            db, str(user.id), action.action_type, now - timedelta(hours=24)
        )
        if executed_today >= limit:
            raise LinkedInRateLimitError("Limite diário de ações atingido.")
    action.status = LinkedInActionStatus.EXECUTING.value
    action.attempts = (action.attempts or 0) + 1
    action.updated_at = now
    await db.flush()
    return action


async def complete_action(
    db: AsyncSession,
    user: UserORM,
    action_id: UUID,
    result: LinkedInActionResult,
) -> dict:
    action = await _get_owned_action(db, user, action_id)
    if action.status != LinkedInActionStatus.EXECUTING.value:
        raise LinkedInConflict("A ação não está em execução.")
    settings = await get_or_create_settings(db, user.id)
    now = _utcnow()
    result_data = result.model_dump(mode="json")
    lead = await db.get(LeadORM, action.lead_id) if action.lead_id else None
    conversation = (
        await db.get(LinkedInConversationORM, action.conversation_id)
        if action.conversation_id
        else None
    )
    if lead is None and conversation is not None and conversation.lead_id:
        lead = await db.get(LeadORM, conversation.lead_id)

    if result.status in {"failed", "blocked"}:
        action.status = result.status
        action.guard_reason = (result.detail or "Falha ao executar ação no LinkedIn.")[:2000]
        action.result = result_data
        action.executed_at = now
        action.updated_at = now
        if result.connection_degree:
            await _apply_degree(
                db, lead=lead, conversation=conversation, degree=result.connection_degree, now=now
            )
        await db.flush()
        return {"action": action, "_stage_changes": []}

    stage_changes: dict[str, dict] = {}
    if action.action_type == LinkedInActionType.VERIFY.value:
        if not result.connection_degree:
            action.status = LinkedInActionStatus.FAILED.value
            action.guard_reason = "Não foi possível identificar o grau de conexão no perfil."
        else:
            await _apply_degree(
                db, lead=lead, conversation=conversation, degree=result.connection_degree, now=now
            )
            action.status = LinkedInActionStatus.DONE.value
    elif action.action_type == LinkedInActionType.INVITE.value:
        if lead is not None:
            note = ((action.payload or {}).get("note") or "").strip()
            await create_touch(
                db,
                company_id=lead.company_id,
                contact_id=lead.id,
                channel="linkedin",
                date=(_to_naive_utc(result.sent_at) or now).date().isoformat(),
                summary="Convite de conexão enviado",
                text=note or "Convite de conexão enviado via LinkedIn.",
                author=user.username,
            )
            old_stage = lead.stage
            _add_tag(lead, "convite-enviado")
            if await _advance_stage(db, lead, LeadStage.CONTACTED, now):
                _merge_stage_changes(
                    stage_changes,
                    {
                        "lead_id": str(lead.id),
                        "old_stage": _value(old_stage),
                        "new_stage": _value(lead.stage),
                    },
                )
        action.status = LinkedInActionStatus.DONE.value
    elif action.action_type == LinkedInActionType.MESSAGE.value:
        if conversation is not None and (result.thread_url or result.thread_key):
            if result.thread_url:
                conversation.thread_url = result.thread_url[:500]
            thread_key = (result.thread_key or "") or thread_key_from_url(result.thread_url)
            if thread_key and conversation.thread_key.startswith(
                ("participant:", "lead:", "unknown:")
            ):
                existing = await db.execute(
                    select(LinkedInConversationORM.id).where(
                        LinkedInConversationORM.user_id == str(user.id),
                        LinkedInConversationORM.thread_key == thread_key,
                        LinkedInConversationORM.id != conversation.id,
                    )
                )
                if existing.scalar_one_or_none() is None:
                    conversation.thread_key = thread_key[:255]
        if result.connection_degree:
            await _apply_degree(
                db, lead=lead, conversation=conversation, degree=result.connection_degree, now=now
            )
        if conversation is not None:
            text = ((action.payload or {}).get("message") or "").strip()
            created, stage_change = await _store_message(
                db,
                user=user,
                settings=settings,
                conversation=conversation,
                lead=lead,
                direction=LinkedInMessageDirection.OUTBOUND,
                text=text,
                sent_at=result.sent_at,
                external_id=result.external_message_id or f"action:{action.id}",
                sender_name=user.username,
                sender_linkedin_url=None,
                now=now,
            )
            _merge_stage_changes(stage_changes, stage_change)
        action.status = LinkedInActionStatus.DONE.value
    else:  # pragma: no cover
        action.status = LinkedInActionStatus.FAILED.value
        action.guard_reason = "Tipo de ação desconhecido."

    action.result = result_data
    if action.status == LinkedInActionStatus.DONE.value:
        action.guard_reason = None
    action.executed_at = now
    action.updated_at = now
    await db.flush()
    return {"action": action, "_stage_changes": list(stage_changes.values())}


async def list_actions(
    db: AsyncSession,
    user: UserORM,
    *,
    status: str | None = None,
    action_type: str | None = None,
    limit: int = 50,
) -> list[LinkedInActionORM]:
    query = select(LinkedInActionORM).where(LinkedInActionORM.user_id == str(user.id))
    if status:
        query = query.where(LinkedInActionORM.status == status)
    if action_type:
        query = query.where(LinkedInActionORM.action_type == action_type)
    query = query.order_by(LinkedInActionORM.created_at.desc()).limit(max(1, min(limit, 200)))
    result = await db.execute(query)
    return list(result.scalars().all())


def _is_new_accepted_lead(lead: LeadORM) -> bool:
    tags = {str(tag) for tag in (lead.tags or [])}
    # "Novos leads" means invites sent through uPlay Leads that were later accepted.
    # Legacy/imported connections tagged only conexao-aceita are not new invited leads.
    if "convite-enviado" not in tags:
        return False
    if "conexao-aceita" in tags:
        return True
    info = lead.contact_info or {}
    return normalize_connection_degree(info.get("linkedin_degree")) == DEGREE_FIRST


def serialize_new_lead(lead: LeadORM) -> dict:
    info = lead.contact_info or {}
    return {
        "id": str(lead.id),
        "name": lead.name,
        "linkedin_url": info.get("linkedin"),
        "connection_degree": normalize_connection_degree(info.get("linkedin_degree")),
        "title": info.get("title"),
        "company": info.get("company"),
        "city": info.get("city"),
        "email": info.get("email"),
        "phone": info.get("phone"),
        "stage": _value(lead.stage),
        "source": _value(lead.source),
        "tags": list(lead.tags or []),
        "connected_at": info.get("linkedin_connected_at"),
        "created_at": _iso(lead.created_at),
        "updated_at": _iso(lead.updated_at),
    }


async def list_new_leads(
    db: AsyncSession, user: UserORM, *, limit: int = 100
) -> list[LeadORM]:
    """Leads invited through uPlay Leads that accepted (convite-enviado + 1st degree)."""
    result = await db.execute(select(LeadORM).order_by(LeadORM.updated_at.desc()))
    accepted = [lead for lead in result.scalars().all() if _is_new_accepted_lead(lead)]
    return accepted[: max(1, min(limit, 200))]


def serialize_candidate(candidate: LinkedInCandidateORM) -> dict:
    return {
        "id": str(candidate.id),
        "linkedin_url": candidate.linkedin_url,
        "name": candidate.name,
        "headline": candidate.headline,
        "company": candidate.company,
        "location": candidate.location,
        "connection_degree": candidate.connection_degree,
        "is_network": is_first_degree_connection(candidate.connection_degree),
        "mutual_connections": candidate.mutual_connections,
        "source_query": candidate.source_query,
        "status": candidate.status,
        "lead_id": str(candidate.lead_id) if candidate.lead_id else None,
        "created_at": _iso(candidate.created_at),
        "updated_at": _iso(candidate.updated_at),
    }


async def capture_discoveries(
    db: AsyncSession, user: UserORM, payload: LinkedInDiscoveryRequest
) -> dict:
    stats = {"created": 0, "updated": 0, "duplicates": 0}
    now = _utcnow()
    for profile in payload.profiles:
        await _capture_profile(db, user, profile, payload.source_query, now, stats)
    return stats


async def _capture_profile(
    db: AsyncSession,
    user: UserORM,
    profile: LinkedInDiscoveryProfile,
    source_query: str | None,
    now: datetime,
    stats: dict,
) -> None:
    url = canonical_linkedin_profile_url(profile.linkedin_url)
    if not url:
        return
    existing_lead = await _find_lead_by_linkedin(db, url)
    if existing_lead is not None:
        stats["duplicates"] += 1
        if profile.connection_degree:
            await _apply_degree(
                db, lead=existing_lead, conversation=None, degree=profile.connection_degree, now=now
            )
        return
    result = await db.execute(
        select(LinkedInCandidateORM).where(
            LinkedInCandidateORM.user_id == str(user.id),
            LinkedInCandidateORM.linkedin_url == url,
        )
    )
    candidate = result.scalar_one_or_none()
    if candidate is not None:
        candidate.name = profile.name.strip()[:200]
        candidate.headline = (profile.headline or "").strip()[:500] or None
        candidate.company = (profile.company or "").strip()[:200] or None
        candidate.location = (profile.location or "").strip()[:200] or None
        if profile.connection_degree:
            candidate.connection_degree = normalize_connection_degree(profile.connection_degree)
        candidate.mutual_connections = (profile.mutual_connections or "").strip()[:120] or None
        candidate.source_query = (source_query or profile.source_query or "").strip()[:300] or None
        candidate.updated_at = now
        stats["updated"] += 1
        return
    db.add(
        LinkedInCandidateORM(
            user_id=str(user.id),
            linkedin_url=url,
            name=profile.name.strip()[:200],
            headline=(profile.headline or "").strip()[:500] or None,
            company=(profile.company or "").strip()[:200] or None,
            location=(profile.location or "").strip()[:200] or None,
            connection_degree=normalize_connection_degree(profile.connection_degree),
            mutual_connections=(profile.mutual_connections or "").strip()[:120] or None,
            source_query=(source_query or profile.source_query or "").strip()[:300] or None,
            status="new",
            created_at=now,
            updated_at=now,
        )
    )
    await db.flush()
    stats["created"] += 1


async def list_discoveries(
    db: AsyncSession, user: UserORM, *, status: str | None = "new", limit: int = 100
) -> list[LinkedInCandidateORM]:
    query = select(LinkedInCandidateORM).where(LinkedInCandidateORM.user_id == str(user.id))
    if status:
        query = query.where(LinkedInCandidateORM.status == status)
    query = query.order_by(LinkedInCandidateORM.created_at.desc()).limit(max(1, min(limit, 200)))
    result = await db.execute(query)
    return list(result.scalars().all())


async def _get_owned_candidate(
    db: AsyncSession, user: UserORM, candidate_id: UUID
) -> LinkedInCandidateORM:
    candidate = await db.get(LinkedInCandidateORM, candidate_id)
    if candidate is None or str(candidate.user_id) != str(user.id):
        raise LinkedInNotFound("Perfil descoberto não encontrado.")
    return candidate


async def import_candidate(db: AsyncSession, user: UserORM, candidate_id: UUID) -> LeadORM:
    candidate = await _get_owned_candidate(db, user, candidate_id)
    if candidate.lead_id:
        lead = await db.get(LeadORM, candidate.lead_id)
        if lead is not None:
            candidate.status = "imported"
            return lead
    existing = await _find_lead_by_linkedin(db, candidate.linkedin_url)
    if existing is not None:
        candidate.lead_id = existing.id
        candidate.status = "imported"
        candidate.updated_at = _utcnow()
        await db.flush()
        return existing
    lead = await _create_lead_record(
        db,
        user=user,
        name=candidate.name,
        linkedin_url=candidate.linkedin_url,
        degree=candidate.connection_degree,
        company_name=candidate.company,
        headline=candidate.headline,
        location=candidate.location,
        tags=["linkedin-descoberto"],
    )
    candidate.lead_id = lead.id
    candidate.status = "imported"
    candidate.updated_at = _utcnow()
    await db.flush()
    return lead


async def dismiss_candidate(
    db: AsyncSession, user: UserORM, candidate_id: UUID
) -> LinkedInCandidateORM:
    candidate = await _get_owned_candidate(db, user, candidate_id)
    candidate.status = "dismissed"
    candidate.updated_at = _utcnow()
    await db.flush()
    return candidate


async def invite_candidate(
    db: AsyncSession, user: UserORM, candidate_id: UUID, note: str | None, auto_approve: bool
) -> tuple[LinkedInActionORM, LeadORM]:
    await _get_owned_candidate(db, user, candidate_id)
    lead = await import_candidate(db, user, candidate_id)
    action = await create_action(
        db,
        user,
        LinkedInActionCreateRequest(
            action_type=LinkedInActionType.INVITE,
            lead_id=lead.id,
            note=note,
            auto_approve=auto_approve,
        ),
    )
    return action, lead


async def get_status(db: AsyncSession, user: UserORM) -> dict:
    settings = await get_or_create_settings(db, user.id)
    conversations = await db.execute(
        select(func.count())
        .select_from(LinkedInConversationORM)
        .where(
            LinkedInConversationORM.user_id == str(user.id),
            LinkedInConversationORM.thread_key != "thread:new",
        )
    )
    candidates = await db.execute(
        select(func.count())
        .select_from(LinkedInCandidateORM)
        .where(
            LinkedInCandidateORM.user_id == str(user.id),
            LinkedInCandidateORM.status == "new",
        )
    )
    action_counts = await db.execute(
        select(LinkedInActionORM.status, func.count())
        .where(LinkedInActionORM.user_id == str(user.id))
        .group_by(LinkedInActionORM.status)
    )
    leads = await db.execute(select(func.count()).select_from(LeadORM))
    new_leads = await list_new_leads(db, user, limit=200)
    counts = {status: int(count) for status, count in action_counts.all()}
    return {
        "settings": serialize_settings(settings),
        "connected": bool(
            settings.last_seen_at and (_utcnow() - settings.last_seen_at) <= timedelta(minutes=5)
        ),
        "conversations": int(conversations.scalar_one() or 0),
        "new_candidates": int(candidates.scalar_one() or 0),
        "new_leads": len(new_leads),
        "actions": counts,
        "leads": int(leads.scalar_one() or 0),
    }


async def authenticate_extension_token(
    db: AsyncSession, token: str, required_scope: str
) -> UserORM:
    token = (token or "").strip()
    if not token or not token.startswith("adk_"):
        raise LinkedInError("Token inválido.", status_code=401)
    result = await db.execute(
        select(McpApiKeyORM).where(McpApiKeyORM.token_hash == hash_api_token(token))
    )
    key = result.scalar_one_or_none()
    if key is None:
        raise LinkedInError("Token inválido.", status_code=401)
    now = _utcnow()
    status = key_status(key.revoked_at, key.expires_at, now)
    if status == "revoked":
        raise LinkedInError("Token revogado.", status_code=401)
    if status == "expired":
        raise LinkedInError("Token expirado.", status_code=401)
    if required_scope not in scopes_from_text(key.scopes):
        raise LinkedInError(
            f"O token não possui a permissão necessária: {required_scope}.",
            status_code=403,
        )
    if not mcp_rate_limiter.allow(str(key.id), key.rate_limit_per_minute):
        raise LinkedInRateLimitError("Limite de requisições por minuto excedido.")
    user = await db.get(UserORM, key.user_id)
    if user is None or not user.is_active:
        raise LinkedInError("Usuário inativo.", status_code=401)
    key.last_used_at = now
    db.add(McpKeyUsageORM(key_id=str(key.id), used_at=now, action=f"linkedin:{required_scope}"))
    await db.flush()
    return user


CONTACT_FIELDS = (
    ("email", "E-mail"),
    ("phone", "Telefone"),
    ("site", "Site"),
    ("address", "Endereço"),
    ("aniversario", "Aniversário"),
    ("linkedin_connected_at", "Conexão desde"),
)
_PRESENCE_SUFFIX_RE = re.compile(
    r"\s+(?:"
    r"o\s+status\s+est[áa](?:\s+dispon[íi]vel|\s+on-?line|\s+online|\s+ativo(?:\s+agora)?|"
    r"\s+ausente|\s+offline|\s+ocupad[oa])?"
    r"|status\s+is\s+(?:online|offline|active|away|busy)"
    r"|active\s+now|online\s+now"
    r"|dispon[íi]vel(?:\s+agora)?"
    r"|dispositivo\s+m[óo]vel"
    r"|mobile\b"
    r"|•\s*h[áa]\s+\d+.*"
    r"|(?:1\s*(?:st|º|°|er)|2\s*(?:nd|º|°|e)|3\s*(?:rd|º|°|e)\+?)(?:\s*grau|\s*degree)?"
    r"|(?:1|2|3)\s*[º°]?\s*(?:grau|degree)\+?"
    r")(?!\w).*$",
    re.IGNORECASE | re.DOTALL,
)
_LINKEDIN_SUFFIX_RE = re.compile(r"\s*\|\s*LinkedIn(?:\s*:.*)?$", re.IGNORECASE)


def _clean_profile_name(value: str | None) -> str | None:
    raw = " ".join(str(value or "").strip().split())
    if not raw:
        return None
    cleaned = _PRESENCE_SUFFIX_RE.sub("", raw).strip()
    cleaned = _LINKEDIN_SUFFIX_RE.sub("", cleaned).strip()
    return cleaned[:200] or None


def _normalize_person_name(value: str | None) -> str:
    raw = _clean_profile_name(value) or ""
    ascii_value = (
        unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").casefold()
    )
    return " ".join(re.sub(r"[^a-z0-9\s]", " ", ascii_value).split())


async def _find_lead_by_name(db: AsyncSession, name: str | None) -> tuple[LeadORM | None, bool]:
    key = _normalize_person_name(name)
    if not key:
        return None, False
    rows = await db.execute(select(LeadORM).order_by(LeadORM.created_at))
    matches = [lead for lead in rows.scalars().all() if _normalize_person_name(lead.name) == key]
    if len(matches) == 1:
        return matches[0], False
    return None, len(matches) > 1


def _clean_contact_values(values: list[str] | None, *, max_length: int = 500) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        value = " ".join(str(raw or "").strip().split())
        if not value:
            continue
        value = value[:max_length]
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(value)
    return cleaned


async def list_contact_capture_targets(
    db: AsyncSession, user: UserORM, *, limit: int = 25
) -> dict:
    """Return leads with a LinkedIn URL missing either email or phone."""
    rows = await db.execute(select(LeadORM).order_by(LeadORM.created_at))
    targets: list[dict] = []
    for lead in rows.scalars().all():
        info = lead.contact_info or {}
        url = canonical_linkedin_profile_url(info.get("linkedin"))
        if not url or "linkedin.com/in/" not in url:
            continue
        degree = normalize_connection_degree(info.get("linkedin_degree"))
        if degree and degree != DEGREE_FIRST:
            continue
        email = str(info.get("email") or "").strip()
        phone = str(info.get("phone") or "").strip()
        missing: list[str] = []
        if not email:
            missing.append("email")
        if not phone:
            missing.append("phone")
        if not missing:
            continue
        targets.append(
            {
                "lead_id": str(lead.id),
                "name": lead.name,
                "linkedin_url": url,
                "missing": missing,
                "has_email": bool(email),
                "has_phone": bool(phone),
            }
        )
    targets.sort(key=lambda item: (-len(item["missing"]), (item["name"] or "").casefold()))
    total = len(targets)
    return {"total": total, "targets": targets[: max(1, min(limit, 100))]}


async def capture_company_profile(
    db: AsyncSession, user: UserORM, payload: LinkedInCompanyProfileRequest
) -> dict:
    """Preview or apply company fields captured from a LinkedIn company page."""
    company: CompanyORM | None = None
    if payload.company_id is not None:
        company = await db.get(CompanyORM, payload.company_id)
    elif payload.name:
        normalized = normalize_company_name(payload.name)
        if normalized:
            result = await db.execute(
                select(CompanyORM)
                .where(CompanyORM.normalized_name == normalized)
                .order_by(CompanyORM.created_at)
                .limit(1)
            )
            company = result.scalar_one_or_none()
    company_name = (
        " ".join((payload.name or "").strip().split())[:255]
        or (company.name if company is not None else None)
    )
    captured = {
        "name": company_name,
        "linkedin": canonical_linkedin_company_url(payload.linkedin) if payload.linkedin else None,
        "sector": " ".join((payload.sector or "").strip().split())[:120] or None,
        "city": " ".join((payload.city or "").strip().split())[:120] or None,
        "site": " ".join((payload.site or "").strip().split())[:500] or None,
    }
    if company is None:
        return {
            "matched": False,
            "company_id": None,
            "company_name": company_name,
            "linkedin": captured["linkedin"],
            "fields": [],
            "captured": captured,
            "applied": False,
            "updated_fields": [],
            "detail": "Empresa não encontrada.",
        }

    fields: list[dict] = []
    updates: dict[str, str] = {}
    for field, label in (
        ("sector", "Setor"),
        ("city", "Cidade"),
        ("site", "Site"),
        ("linkedin", "LinkedIn"),
    ):
        value = captured.get(field)
        if not value:
            continue
        current = getattr(company, field, None)
        current_text = str(current).strip() if current not in (None, "") else None
        changed = current_text != value
        fields.append(
            {
                "field": field,
                "label": label,
                "current": current_text,
                "captured": value,
                "changed": changed,
            }
        )
        if changed:
            updates[field] = value

    detail = None
    if not any(captured.get(field) for field in ("sector", "city", "site", "linkedin")):
        detail = "Nenhum dado da empresa visível foi encontrado nesta página do LinkedIn."
    applied = False
    updated_fields: list[str] = []
    if payload.apply and updates:
        await update_company_fields(db, company, updates, validate_owner=False)
        await db.flush()
        applied = True
        updated_fields = list(updates.keys())
    return {
        "matched": True,
        "company_id": str(company.id),
        "company_name": company.name,
        "linkedin": getattr(company, "linkedin", None) or captured["linkedin"],
        "fields": fields,
        "captured": captured,
        "applied": applied,
        "updated_fields": updated_fields,
        "detail": detail,
    }


async def capture_profile_contact(
    db: AsyncSession, user: UserORM, payload: LinkedInProfileContactRequest
) -> dict:
    """Preview (or apply after approval) contact fields captured from a LinkedIn profile."""
    profile_url = canonical_linkedin_profile_url(payload.profile_url) or payload.profile_url
    captured_name = _clean_profile_name(payload.name)
    match_method = "linkedin"
    if payload.lead_id is not None:
        lead = await db.get(LeadORM, payload.lead_id)
        match_method = "lead_id"
        if lead is None:
            return {
                "matched": False,
                "lead_id": None,
                "lead_name": None,
                "profile_url": profile_url,
                "fields": [],
                "captured": {"profile_url": profile_url, "name": captured_name},
                "applied": False,
                "updated_fields": [],
                "detail": "Lead informado não foi encontrado.",
            }
    else:
        lead = await _find_lead_by_linkedin(db, profile_url)
        if lead is None and captured_name:
            lead, ambiguous = await _find_lead_by_name(db, captured_name)
            match_method = "name"
            if ambiguous:
                return {
                    "matched": False,
                    "lead_id": None,
                    "lead_name": None,
                    "profile_url": profile_url,
                    "fields": [],
                    "captured": {"profile_url": profile_url, "name": captured_name},
                    "applied": False,
                    "updated_fields": [],
                    "detail": (
                        "Mais de um lead tem este nome; ajuste a URL do LinkedIn do lead "
                        "ou capture por um perfil com URL correspondente."
                    ),
                }
    captured = {
        "profile_url": profile_url,
        "name": captured_name,
        "headline": " ".join((payload.headline or "").strip().split())[:500] or None,
        "title": " ".join((payload.title or "").strip().split())[:200] or None,
        "company": " ".join((payload.company or "").strip().split())[:255] or None,
        "city": " ".join((payload.city or "").strip().split())[:120] or None,
        "emails": _clean_contact_values(payload.emails, max_length=320),
        "phones": _clean_contact_values(payload.phones, max_length=80),
        "websites": _clean_contact_values(payload.websites, max_length=500),
        "address": " ".join((payload.address or "").strip().split())[:500] or None,
        "aniversario": " ".join((payload.aniversario or "").strip().split())[:80] or None,
        "linkedin_connected_at": " ".join((payload.linkedin_connected_at or "").strip().split())[:40] or None,
    }
    if lead is None:
        return {
            "matched": False,
            "lead_id": None,
            "lead_name": None,
            "profile_url": profile_url,
            "fields": [],
            "captured": captured,
            "applied": False,
            "updated_fields": [],
            "detail": (
                "Nenhum lead encontrado para este perfil do LinkedIn. "
                "Verifique se a URL do LinkedIn ou o nome do lead estão corretos."
            ),
        }

    info = dict(lead.contact_info or {})
    normalized_degree = normalize_connection_degree(payload.connection_degree)
    if normalized_degree and normalized_degree != DEGREE_FIRST:
        if payload.apply:
            await _apply_degree(db, lead=lead, conversation=None, degree=normalized_degree, now=_utcnow())
            await db.flush()
        degree_label = "2º" if normalized_degree == "2nd" else "3º+"
        return {
            "matched": True,
            "lead_id": str(lead.id),
            "lead_name": lead.name,
            "profile_url": profile_url,
            "fields": [],
            "captured": {**captured, "connection_degree": normalized_degree},
            "applied": bool(payload.apply),
            "skipped": True,
            "updated_fields": ["linkedin_degree"] if payload.apply else [],
            "detail": f"Perfil de {degree_label} grau; captura ignorada (somente 1º grau).",
        }
    if normalized_degree == DEGREE_FIRST and payload.apply:
        await _apply_degree(db, lead=lead, conversation=None, degree=normalized_degree, now=_utcnow())

    fields: list[dict] = []
    updates: dict[str, str] = {}
    name_changed = bool(captured_name and (lead.name or "").strip() != captured_name)
    name_corrupt = bool(_PRESENCE_SUFFIX_RE.search(lead.name or ""))
    if name_changed and (not payload.only_missing or name_corrupt or match_method == "name"):
        fields.append(
            {
                "field": "name",
                "label": "Nome",
                "current": (lead.name or "").strip() or None,
                "captured": captured_name,
                "changed": True,
            }
        )
        updates["name"] = captured_name

    current_linkedin = str(info.get("linkedin") or "").strip() or None
    if current_linkedin != profile_url:
        fields.append(
            {
                "field": "linkedin",
                "label": "LinkedIn",
                "current": current_linkedin,
                "captured": profile_url,
                "changed": True,
            }
        )
        updates["linkedin"] = profile_url

    for field, label in (("title", "Cargo"), ("company", "Empresa"), ("city", "Cidade")):
        value = captured.get(field)
        if not value:
            continue
        current = info.get(field)
        current_text = str(current).strip() if current not in (None, "") else None
        if payload.only_missing and current_text is not None:
            continue
        changed = current_text != value
        fields.append(
            {
                "field": field,
                "label": label,
                "current": current_text,
                "captured": value,
                "changed": changed,
            }
        )
        if changed:
            updates[field] = value

    candidates = {
        "email": captured["emails"][0] if captured["emails"] else None,
        "phone": captured["phones"][0] if captured["phones"] else None,
        "site": captured["websites"][0] if captured["websites"] else None,
        "address": captured["address"],
        "aniversario": captured["aniversario"],
        "linkedin_connected_at": captured["linkedin_connected_at"],
    }
    for field, label in CONTACT_FIELDS:
        value = candidates.get(field)
        if not value:
            continue
        current = info.get(field)
        current_text = str(current).strip() if current not in (None, "") else None
        changed = current_text != value and (not payload.only_missing or current_text is None)
        if payload.only_missing and current_text is not None:
            continue
        fields.append(
            {
                "field": field,
                "label": label,
                "current": current_text,
                "captured": value,
                "changed": changed,
            }
        )
        if changed:
            updates[field] = value

    has_contact_values = any(candidates.values())
    detail = None
    if not has_contact_values and not any(field["changed"] for field in fields):
        detail = "Nenhum dado de contato visível foi encontrado neste perfil."
    applied = False
    updated_fields: list[str] = []
    if payload.apply and updates:
        new_name = updates.get("name")
        if new_name:
            lead.name = new_name
        contact_updates = {
            key: value
            for key, value in updates.items()
            if key
            in {
                "linkedin",
                "title",
                "company",
                "city",
                "email",
                "phone",
                "site",
                "address",
                "aniversario",
                "linkedin_connected_at",
            }
        }
        if contact_updates:
            _set_lead_contact_info(lead, **contact_updates)
        company_to_link = updates.get("company") or captured.get("company")
        if company_to_link and (updates.get("company") or lead.company_id is None):
            await link_contact_to_company(
                db,
                lead,
                company_to_link,
                defaults={
                    "stage": lead.stage,
                    "owner": lead.owner,
                    "estimated_value": lead.estimated_value,
                    "next_action_date": lead.next_action_date,
                    "next_message": lead.next_message,
                    "city": captured.get("city"),
                },
                validate_owner=False,
            )
        lead.updated_at = _utcnow()
        await db.flush()
        applied = True
        updated_fields = list(updates)
    elif payload.apply and not updates:
        applied = True
        detail = detail or "Os dados capturados já estão iguais aos do lead."

    return {
        "matched": True,
        "lead_id": str(lead.id),
        "lead_name": lead.name,
        "profile_url": profile_url,
        "match_method": match_method,
        "fields": fields,
        "captured": captured,
        "applied": applied,
        "updated_fields": updated_fields,
        "detail": detail,
    }


async def trigger_stage_tasks(db: AsyncSession, stage_changes: list[dict]) -> None:
    """Create the same automatic follow-up tasks as manual stage changes."""
    from apps.api.services.task_automation import TaskAutomationService

    if not stage_changes:
        return
    service = TaskAutomationService(db)
    for change in stage_changes:
        try:
            lead_id = UUID(str(change["lead_id"]))
            stage = LeadStage(change["new_stage"])
        except (ValueError, KeyError, TypeError):
            continue
        await service.create_stage_transition_tasks(lead_id, stage)
