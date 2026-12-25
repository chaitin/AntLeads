"""Single write service for company/contact/touch behavior (Phase 3)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.models import CompanyORM, InteractionORM, LeadORM, UserORM
from apps.api.services.companies import normalize_company_name
from packages.core.models.lead import (
    ContactInfo,
    DecisionRole,
    InteractionType,
    LeadPriority,
    LeadStage,
)
from packages.core.schemas.lead import validate_iso_date

NEGOTIATION_FIELDS = (
    "stage",
    "owner",
    "estimated_value",
    "next_action_date",
    "next_message",
)
COMPANY_UPDATE_FIELDS = {
    "name",
    "sector",
    "city",
    "site",
    "linkedin",
    "stage",
    "owner",
    "estimated_value",
    "next_action_date",
    "next_message",
    "next_touch_date",
    "archived_at",
}
ALLOWED_TOUCH_CHANNELS = {item.value for item in InteractionType}


class CompanyExistsError(ValueError):
    """Raised when creating a company whose normalized name already exists."""


async def validate_company_owner(session: AsyncSession, owner: str | None) -> str | None:
    if owner is None:
        return None
    cleaned = str(owner).strip()
    if not cleaned:
        return None
    result = await session.execute(
        select(UserORM).where(
            func.lower(UserORM.username) == cleaned.lower(),
            UserORM.is_active.is_(True),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise ValueError(f"Responsável não encontrado na equipe: '{owner}'.")
    return user.username


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _validated_estimated_value(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    if number < 0:
        raise ValueError("estimated_value must be zero or greater")
    return number


def _validated_message(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not text.strip():
        return None
    if len(text) > 2000:
        raise ValueError("next_message must be at most 2000 characters")
    return text


def apply_company_mirror(company: CompanyORM, lead: LeadORM) -> None:
    """Mirror canonical company negotiation fields into a linked contact."""
    lead.stage = company.stage
    lead.owner = company.owner
    lead.estimated_value = company.estimated_value
    lead.next_action_date = company.next_action_date
    lead.next_message = company.next_message


async def sync_company_to_contacts(session: AsyncSession, company: CompanyORM) -> int:
    """Synchronize all contacts linked to a company in the current transaction."""
    result = await session.execute(select(LeadORM).where(LeadORM.company_id == company.id))
    leads = result.scalars().all()
    for lead in leads:
        apply_company_mirror(company, lead)
    return len(leads)


async def _find_company_by_normalized(session: AsyncSession, normalized: str) -> CompanyORM | None:
    result = await session.execute(
        select(CompanyORM).where(CompanyORM.normalized_name == normalized)
    )
    return result.scalar_one_or_none()


def _company_values_from_defaults(defaults: dict | None, owner: str | None = None) -> dict:
    defaults = defaults or {}
    stage = defaults.get("stage") or LeadStage.NEW
    if isinstance(stage, str):
        try:
            stage = (
                LeadStage[stage.upper()]
                if stage.upper() in LeadStage.__members__
                else LeadStage(stage)
            )
        except ValueError:
            stage = LeadStage.NEW
    return {
        "sector": _clean_optional_text(defaults.get("sector")),
        "city": _clean_optional_text(defaults.get("city")),
        "site": _clean_optional_text(defaults.get("site")),
        "linkedin": _clean_optional_text(defaults.get("linkedin")),
        "stage": stage,
        "owner": owner if owner is not None else _clean_optional_text(defaults.get("owner")),
        "estimated_value": _validated_estimated_value(defaults.get("estimated_value")),
        "next_action_date": validate_iso_date(defaults.get("next_action_date"), "next_action_date"),
        "next_message": _validated_message(defaults.get("next_message")),
        "next_touch_date": validate_iso_date(defaults.get("next_touch_date"), "next_touch_date"),
    }


async def get_or_create_company(
    session: AsyncSession,
    company_name: str | None,
    defaults: dict | None = None,
    *,
    validate_owner: bool = True,
) -> CompanyORM | None:
    """Find or create the company by normalized name; empty names return None."""
    cleaned = _clean_optional_text(company_name)
    normalized = normalize_company_name(cleaned)
    if not normalized:
        return None
    existing = await _find_company_by_normalized(session, normalized)
    if existing:
        return existing
    values = _company_values_from_defaults(defaults)
    if validate_owner:
        values["owner"] = await validate_company_owner(session, values.get("owner"))
    else:
        values["owner"] = _clean_optional_text(values.get("owner"))
    now = datetime.utcnow()
    company = CompanyORM(
        name=cleaned,
        normalized_name=normalized,
        created_at=now,
        updated_at=now,
        **values,
    )
    session.add(company)
    await session.flush()
    return company


async def create_company_record(
    session: AsyncSession,
    *,
    name: str,
    sector: str | None = None,
    city: str | None = None,
    site: str | None = None,
    linkedin: str | None = None,
    stage: LeadStage = LeadStage.NEW,
    owner: str | None = None,
    estimated_value: float | None = None,
    next_action_date: str | None = None,
    next_message: str | None = None,
    next_touch_date: str | None = None,
    archived_at: datetime | None = None,
) -> CompanyORM:
    cleaned = _clean_optional_text(name)
    normalized = normalize_company_name(cleaned)
    if not cleaned or not normalized:
        raise ValueError("company name is required")
    if await _find_company_by_normalized(session, normalized):
        raise CompanyExistsError(f"Company already exists: {cleaned}")
    validated_owner = await validate_company_owner(session, owner)
    now = datetime.utcnow()
    company = CompanyORM(
        name=cleaned,
        normalized_name=normalized,
        sector=_clean_optional_text(sector),
        city=_clean_optional_text(city),
        site=_clean_optional_text(site),
        linkedin=_clean_optional_text(linkedin),
        stage=stage,
        owner=validated_owner,
        estimated_value=_validated_estimated_value(estimated_value),
        next_action_date=validate_iso_date(next_action_date, "next_action_date"),
        next_message=_validated_message(next_message),
        next_touch_date=validate_iso_date(next_touch_date, "next_touch_date"),
        archived_at=archived_at,
        created_at=now,
        updated_at=now,
    )
    session.add(company)
    await session.flush()
    return company


async def link_contact_to_company(
    session: AsyncSession,
    lead: LeadORM,
    company_name: str | None,
    defaults: dict | None = None,
    *,
    validate_owner: bool = True,
) -> CompanyORM | None:
    """Create/link company by normalized name; always mirror canonical values to contact."""
    company = await get_or_create_company(
        session, company_name, defaults=defaults, validate_owner=validate_owner
    )
    if company is None:
        lead.company_id = None
        return None
    lead.company_id = company.id
    apply_company_mirror(company, lead)
    return company


async def update_company_fields(
    session: AsyncSession,
    company: CompanyORM,
    updates: dict,
    *,
    validate_owner: bool = True,
) -> CompanyORM:
    """Update company fields and synchronize contacts mirror in the same transaction."""
    if not updates:
        return company
    # Validate before mutating anything.
    name_update = None
    normalized_update = None
    if "name" in updates:
        name_update = _clean_optional_text(updates["name"])
        if not name_update:
            raise ValueError("company name is required")
        normalized_update = normalize_company_name(name_update)
        existing = await _find_company_by_normalized(session, normalized_update)
        if existing and existing.id != company.id:
            raise CompanyExistsError(f"Company already exists: {name_update}")
    validated = {}
    if "owner" in updates:
        if validate_owner:
            validated["owner"] = await validate_company_owner(session, updates["owner"])
        else:
            validated["owner"] = _clean_optional_text(updates["owner"])
    if "estimated_value" in updates:
        validated["estimated_value"] = _validated_estimated_value(updates["estimated_value"])
    for field in ("next_action_date", "next_touch_date"):
        if field in updates:
            validated[field] = validate_iso_date(updates[field], field)
    if "next_message" in updates:
        validated["next_message"] = _validated_message(updates["next_message"])
    if "stage" in updates and updates["stage"] is not None:
        stage = updates["stage"]
        if isinstance(stage, str):
            try:
                stage = LeadStage(stage)
            except ValueError:
                try:
                    stage = LeadStage[stage.upper()]
                except KeyError as exc:
                    raise ValueError(f"Invalid stage: {stage}") from exc
        validated["stage"] = stage
    if "archived_at" in updates:
        validated["archived_at"] = updates["archived_at"]

    if name_update is not None:
        company.name = name_update
        company.normalized_name = normalized_update
    for field in ("sector", "city", "site", "linkedin"):
        if field in updates:
            setattr(company, field, _clean_optional_text(updates[field]))
    for field, value in validated.items():
        setattr(company, field, value)
    company.updated_at = datetime.utcnow()

    result = await session.execute(select(LeadORM).where(LeadORM.company_id == company.id))
    leads = result.scalars().all()
    for lead in leads:
        if name_update is not None:
            contact_info = dict(lead.contact_info or {})
            contact_info["company"] = name_update
            lead.contact_info = contact_info
        apply_company_mirror(company, lead)
    await session.flush()
    return company


async def create_contact_for_company(
    session: AsyncSession, company: CompanyORM, payload
) -> LeadORM:
    """Create a contact under a company and mirror company negotiation fields."""
    role = payload.decision_role
    if isinstance(role, str):
        role = DecisionRole(role)
    contact_info = ContactInfo(
        company=company.name,
        title=_clean_optional_text(payload.title),
        email=_clean_optional_text(payload.email),
        phone=_clean_optional_text(payload.phone),
        linkedin=payload.linkedin,
        site=_clean_optional_text(payload.site),
        website=_clean_optional_text(payload.website),
        aniversario=_clean_optional_text(payload.aniversario),
    ).model_dump(exclude_none=True)
    now = datetime.utcnow()
    lead = LeadORM(
        name=payload.name.strip(),
        source=payload.source,
        stage=company.stage,
        priority=LeadPriority.MEDIUM,
        score=0,
        decision_role=role.value,
        company_id=company.id,
        contact_info=contact_info,
        tags=list(payload.tags or []),
        notes=payload.notes,
        owner=company.owner,
        estimated_value=company.estimated_value,
        next_action_date=company.next_action_date,
        next_message=company.next_message,
        created_at=now,
        updated_at=now,
    )
    apply_company_mirror(company, lead)
    session.add(lead)
    await session.flush()
    return lead


async def update_contact_fields(session: AsyncSession, lead: LeadORM, updates: dict) -> LeadORM:
    """Update contact fields while preserving company-owned negotiation fields."""
    contact_fields = {"email", "phone", "linkedin", "site", "website", "aniversario", "title"}
    if "company" in updates:
        raise ValueError("Use the lead/company link flow to change a contact's company")
    if "decision_role" in updates and updates["decision_role"] is not None:
        role = updates["decision_role"]
        if isinstance(role, str):
            role = DecisionRole(role)
        lead.decision_role = role.value
    if "name" in updates and updates["name"] is not None:
        lead.name = str(updates["name"]).strip()
    if "notes" in updates:
        lead.notes = updates["notes"]
    if "tags" in updates and updates["tags"] is not None:
        lead.tags = list(updates["tags"])
    contact_updates = {key: updates[key] for key in contact_fields if key in updates}
    if contact_updates:
        current = dict(lead.contact_info or {})
        for key, value in contact_updates.items():
            if value is None and key in {"site", "website", "aniversario"}:
                current.pop(key, None)
            elif key == "linkedin":
                current["linkedin"] = value or None
            elif value is not None:
                current[key] = str(value).strip()
        # Revalidate contact info (normalizes linkedin).
        lead.contact_info = ContactInfo(**current).model_dump(exclude_none=True)
    lead.updated_at = datetime.utcnow()
    await session.flush()
    return lead


def _validate_touch_date(value: str | None) -> str:
    parsed = validate_iso_date(value, "date")
    return parsed or datetime.utcnow().date().isoformat()


async def create_touch(
    session: AsyncSession,
    *,
    company_id: UUID | None,
    contact_id: UUID | None,
    channel: str,
    date: str | None = None,
    summary: str | None = None,
    text: str | None = "",
    author: str | None = None,
) -> InteractionORM:
    if channel not in ALLOWED_TOUCH_CHANNELS:
        raise ValueError(f"Invalid channel: {channel}")
    text_value = str(text or "").strip()
    summary_value = _clean_optional_text(summary)
    if not text_value and not summary_value:
        raise ValueError("Informe um resumo ou texto.")
    if company_id is not None:
        if not await session.get(CompanyORM, company_id):
            raise ValueError("Company not found")
    if contact_id is not None:
        contact = await session.get(LeadORM, contact_id)
        if not contact:
            raise ValueError("Contact not found")
        if company_id is not None and contact.company_id != company_id:
            raise ValueError("Contact does not belong to this company")
        if company_id is None:
            company_id = contact.company_id
    if company_id is None and contact_id is None:
        raise ValueError("A touch must belong to a company or a contact")
    touch = InteractionORM(
        company_id=company_id,
        lead_id=contact_id,
        type=channel,
        date=_validate_touch_date(date),
        summary=summary_value,
        text=text_value,
        author=_clean_optional_text(author),
        created_at=datetime.utcnow(),
    )
    session.add(touch)
    await session.flush()
    return touch


async def resolve_touch_author(session: AsyncSession, request, requested: str | None) -> str | None:
    """Derive author from session user, else use the trusted service/MCP payload."""
    session_data = getattr(request, "scope", {}).get("session") if request is not None else None
    user_id = session_data.get("user_id") if isinstance(session_data, dict) else None
    if user_id:
        user = await session.get(UserORM, user_id)
        if user:
            return user.username
    return _clean_optional_text(requested)
