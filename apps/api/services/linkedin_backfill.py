"""Read-only planning and idempotent application for LinkedIn lead backfill.

Backfill only creates or links leads for already synced conversations that match the
auto-create guardrails. Existing messages are marked as history, so no touches, tags or
stage transitions are generated retroactively.
"""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.models import LinkedInConversationORM, LinkedInSettingsORM, UserORM
from apps.api.services import linkedin as linkedin_service
from packages.core.models.linkedin import (
    DEGREE_FIRST,
    canonical_linkedin_profile_url,
    normalize_connection_degree,
)


def _plan_hash(plan: dict) -> str:
    payload = {
        "eligible": plan.get("eligible", []),
        "skipped": plan.get("skipped", []),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


async def load_linkedin_backfill_plan(session: AsyncSession) -> dict:
    """Build a deterministic dry-run plan for unlinked LinkedIn conversations."""
    result = await session.execute(
        select(LinkedInConversationORM)
        .where(
            LinkedInConversationORM.lead_id.is_(None),
            LinkedInConversationORM.thread_key != "thread:new",
        )
        .order_by(LinkedInConversationORM.created_at, LinkedInConversationORM.id)
    )
    conversations = list(result.scalars().all())
    settings_result = await session.execute(select(LinkedInSettingsORM))
    only_network_by_user = {
        str(settings.user_id): bool(settings.only_network)
        for settings in settings_result.scalars().all()
    }
    eligible: list[dict] = []
    skipped: list[dict] = []
    for conversation in conversations:
        name = linkedin_service._clean_profile_name(conversation.participant_name)
        profile_url = canonical_linkedin_profile_url(conversation.participant_linkedin_url)
        degree = normalize_connection_degree(conversation.connection_degree)
        only_network = only_network_by_user.get(str(conversation.user_id), True)
        reason = None
        if not name:
            reason = "sem_nome"
        elif not profile_url:
            reason = "sem_url"
        elif only_network and degree != DEGREE_FIRST:
            reason = "grau_desconhecido" if not degree else "nao_primeiro_grau"
        item = {
            "conversation_id": str(conversation.id),
            "user_id": str(conversation.user_id),
            "participant_name": name or conversation.participant_name or "",
            "participant_linkedin_url": profile_url,
            "connection_degree": degree,
        }
        if reason:
            skipped.append({**item, "reason": reason})
            continue
        existing_lead = (
            await linkedin_service._find_lead_by_linkedin(session, profile_url)
            if profile_url
            else None
        )
        eligible.append(
            {
                **item,
                "action": "link" if existing_lead is not None else "create",
                "existing_lead_id": str(existing_lead.id) if existing_lead is not None else None,
            }
        )
    summary = {
        "eligible": len(eligible),
        "create": sum(1 for item in eligible if item["action"] == "create"),
        "link": sum(1 for item in eligible if item["action"] == "link"),
        "skipped": len(skipped),
        "skipped_by_reason": {
            reason: sum(1 for item in skipped if item["reason"] == reason)
            for reason in sorted({item["reason"] for item in skipped})
        },
    }
    plan = {"summary": summary, "eligible": eligible, "skipped": skipped}
    plan["plan_hash"] = _plan_hash(plan)
    return plan


def report_for_dry_run(plan: dict) -> dict:
    return {
        "mode": "dry-run",
        "plan_hash": plan["plan_hash"],
        "summary": plan["summary"],
        "eligible": plan["eligible"],
        "skipped": plan["skipped"],
    }


async def apply_linkedin_backfill_plan(session: AsyncSession, plan: dict) -> dict:
    """Create/link leads for eligible conversations without retroactive touches."""
    created = 0
    linked = 0
    skipped = 0
    for item in plan.get("eligible", []):
        conversation = await session.get(LinkedInConversationORM, UUID(item["conversation_id"]))
        user = await session.get(UserORM, item["user_id"])
        if conversation is None or user is None or conversation.lead_id is not None:
            skipped += 1
            continue
        existing_lead = (
            await linkedin_service._find_lead_by_linkedin(
                session, item.get("participant_linkedin_url")
            )
            if item.get("participant_linkedin_url")
            else None
        )
        before_conversation = conversation.lead_id
        if before_conversation is None and existing_lead is not None:
            linked += 1
        else:
            created += 1
        await linkedin_service.import_conversation(session, user, conversation.id)
    await session.commit()
    return {
        "mode": "apply",
        "plan_hash": plan.get("plan_hash"),
        "leads_created": created,
        "leads_linked": linked,
        "skipped": skipped,
    }
