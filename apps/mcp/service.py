"""Tool logic for the uPlay Leads MCP server."""

from datetime import date

from apps.mcp.client import AntLeadsClient
from apps.mcp.context import get_acting_tag, get_acting_user
from packages.core.models.lead import normalize_linkedin_url

STAGES = ["new", "contacted", "qualified", "proposal", "won", "lost"]
SOURCES = [
    "web_form",
    "referral",
    "event",
    "google_ads",
    "linkedin",
    "landing_page",
    "meta_ads",
    "tiktok_ads",
    "import",
    "direct",
    "other",
]
INTERACTION_TYPES = [
    "call",
    "email",
    "whatsapp",
    "linkedin",
    "linkedin_inmail",
    "meeting",
    "phone",
    "note",
]
TOUCH_CHANNELS = ["linkedin", "linkedin_inmail", "email", "whatsapp", "phone", "meeting"]
COMPANY_TOUCH_CHANNELS = TOUCH_CHANNELS
DECISION_ROLES = ["decision_maker", "influencer", "user", "other"]


def _validate_choice(value: str | None, allowed: list[str], field: str) -> None:
    if value is not None and value not in allowed:
        raise ValueError(f"Invalid {field}: {value!r}. Allowed values: {', '.join(allowed)}")


def _validate_date(value: str | None, field: str, *, allow_empty: bool = True) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return "" if allow_empty else None
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field} must be YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise ValueError(f"{field} must be YYYY-MM-DD")
    return text


def _normalize_touches(touches: list[dict] | None) -> list[dict] | None:
    if touches is None:
        return None
    if not isinstance(touches, list):
        raise ValueError("touches must be a list of objects")
    normalized: list[dict] = []
    for item in touches:
        if not isinstance(item, dict):
            raise ValueError("Each touch must be an object")
        channel = item.get("channel") or item.get("canal") or item.get("type")
        if not channel:
            raise ValueError("touch channel is required")
        channel = str(channel).strip()
        _validate_choice(channel, INTERACTION_TYPES, "touch channel")
        touch: dict = {
            "type": channel,
            "text": str(item.get("text") or item.get("texto") or ""),
        }
        date_value = item.get("date") or item.get("data")
        summary = item.get("summary") or item.get("resumo")
        if date_value:
            touch["date"] = _validate_date(str(date_value), "touch date")
        if summary:
            touch["summary"] = str(summary)
        author = get_acting_user()
        if author:
            touch["author"] = author
        normalized.append(touch)
    return normalized


def list_leads(
    client: AntLeadsClient,
    search: str | None = None,
    stage: str | None = None,
    source: str | None = None,
    owner: str | None = None,
    limit: int = 50,
) -> dict:
    """List leads with optional filters."""
    _validate_choice(stage, STAGES, "stage")
    _validate_choice(source, SOURCES, "source")
    return client.list_leads(search=search, stage=stage, source=source, owner=owner, limit=limit)


def get_lead(client: AntLeadsClient, lead_id: str) -> dict:
    """Return a single lead with contact info and touches/interactions."""
    if not lead_id or not lead_id.strip():
        raise ValueError("lead_id is required")
    lead = client.get_lead(lead_id.strip())
    if isinstance(lead, dict):
        lead = {
            **lead,
            "touches": lead.get("interactions", []),
            "proximaMensagem": lead.get("proximaMensagem", lead.get("next_message")),
        }
    return lead


def create_lead(
    client: AntLeadsClient,
    name: str,
    source: str = "referral",
    stage: str = "new",
    score: int | None = None,
    estimated_value: float | None = None,
    owner: str | None = None,
    next_action_date: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    company: str | None = None,
    title: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    next_message: str | None = None,
    proximaMensagem: str | None = None,
    touches: list[dict] | None = None,
    tags: list[str] | None = None,
    notes: str | None = None,
    decision_role: str | None = None,
    agent_tag: str | None = None,
) -> dict:
    """Create a lead. stage must be one of new/contacted/qualified/proposal/won/lost."""
    if not name or not name.strip():
        raise ValueError("name is required")
    if owner is None:
        owner = get_acting_user()
    _validate_choice(source, SOURCES, "source")
    _validate_choice(stage, STAGES, "stage")
    if score is not None and (score < 0 or score > 100):
        raise ValueError("score must be between 0 and 100")
    if estimated_value is not None and estimated_value < 0:
        raise ValueError("estimated_value must be zero or greater")
    next_message = proximaMensagem if proximaMensagem is not None else next_message
    if next_message is not None and len(next_message) > 2000:
        raise ValueError("proximaMensagem must be at most 2000 characters")
    if next_action_date is not None:
        next_action_date = _validate_date(next_action_date, "next_action_date")
    if decision_role is not None:
        _validate_choice(decision_role, DECISION_ROLES, "decision_role")
    contact_info = {
        key: value
        for key, value in {
            "email": email,
            "phone": phone,
            "company": company,
            "title": title,
            "sector": sector,
            "city": city,
            "linkedin": normalize_linkedin_url(linkedin) if linkedin is not None else None,
            "site": site,
            "website": website,
            "aniversario": aniversario,
        }.items()
        if value is not None
    }
    lead_tags = list(tags or [])
    tag = (agent_tag or get_acting_tag() or "").strip()
    if tag and tag.lower() not in {item.lower() for item in lead_tags}:
        lead_tags.append(tag)
    payload = {
        "name": name.strip(),
        "source": source,
        "stage": stage,
        "contact_info": contact_info,
        "tags": lead_tags,
    }
    if score is not None:
        payload["score"] = score
    if estimated_value is not None:
        payload["estimated_value"] = estimated_value
    if owner is not None:
        payload["owner"] = owner
    if next_action_date is not None:
        payload["next_action_date"] = next_action_date or None
    if next_message is not None:
        payload["next_message"] = next_message or None
    if decision_role is not None:
        payload["decision_role"] = decision_role
    if touches is not None:
        payload["touches"] = _normalize_touches(touches)
    if notes is not None:
        payload["notes"] = notes
    created = client.create_lead(payload)
    return {"lead": created}


def update_lead(
    client: AntLeadsClient,
    lead_id: str,
    name: str | None = None,
    source: str | None = None,
    stage: str | None = None,
    score: int | None = None,
    estimated_value: float | None = None,
    owner: str | None = None,
    next_action_date: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    company: str | None = None,
    title: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    next_message: str | None = None,
    proximaMensagem: str | None = None,
    touches: list[dict] | None = None,
    tags: list[str] | None = None,
    notes: str | None = None,
    decision_role: str | None = None,
) -> dict:
    """Update fields of an existing lead; contact fields are merged into contact_info."""
    if not lead_id or not lead_id.strip():
        raise ValueError("lead_id is required")
    _validate_choice(source, SOURCES, "source")
    _validate_choice(stage, STAGES, "stage")
    if score is not None and (score < 0 or score > 100):
        raise ValueError("score must be between 0 and 100")
    if estimated_value is not None and estimated_value < 0:
        raise ValueError("estimated_value must be zero or greater")
    next_message = proximaMensagem if proximaMensagem is not None else next_message
    if next_message is not None and len(next_message) > 2000:
        raise ValueError("proximaMensagem must be at most 2000 characters")
    if next_action_date is not None:
        next_action_date = _validate_date(next_action_date, "next_action_date")
    if decision_role is not None:
        _validate_choice(decision_role, DECISION_ROLES, "decision_role")

    existing = client.get_lead(lead_id.strip())
    updates = {}
    for field, value in {
        "name": name.strip() if isinstance(name, str) else name,
        "source": source,
        "stage": stage,
        "score": score,
        "estimated_value": estimated_value,
        "owner": owner,
        "next_action_date": next_action_date,
        "next_message": next_message,
        "tags": tags,
        "notes": notes,
        "decision_role": decision_role,
    }.items():
        if value is not None:
            updates[field] = value
    if touches is not None:
        updates["touches"] = _normalize_touches(touches)

    contact_updates = {
        key: value
        for key, value in {
            "email": email,
            "phone": phone,
            "company": company,
            "title": title,
            "sector": sector,
            "city": city,
            "linkedin": normalize_linkedin_url(linkedin) if linkedin is not None else None,
            "site": site,
            "website": website,
            "aniversario": aniversario,
        }.items()
        if value is not None
    }
    if contact_updates:
        contact_info = dict(existing.get("contact_info") or {})
        contact_info.update(contact_updates)
        updates["contact_info"] = contact_info

    if not updates:
        raise ValueError("No fields to update were provided")
    updated = client.update_lead(lead_id.strip(), updates)
    return {"lead": updated}


def add_lead_interaction(
    client: AntLeadsClient,
    lead_id: str,
    interaction_type: str,
    text: str,
    date: str | None = None,
    summary: str | None = None,
) -> dict:
    """Register a touch/interaction on a lead."""
    if not lead_id or not lead_id.strip():
        raise ValueError("lead_id is required")
    if not text or not text.strip():
        raise ValueError("text is required")
    _validate_choice(interaction_type, INTERACTION_TYPES, "interaction_type")
    kwargs: dict = {"date": date}
    if summary is not None:
        kwargs["summary"] = summary.strip()
    author = get_acting_user()
    if author:
        kwargs["author"] = author
    interaction = client.add_interaction(lead_id.strip(), interaction_type, text.strip(), **kwargs)
    return {"interaction": interaction}


def delete_lead(client: AntLeadsClient, lead_id: str) -> dict:
    """Permanently delete a lead."""
    if not lead_id or not lead_id.strip():
        raise ValueError("lead_id is required")
    client.delete_lead(lead_id.strip())
    return {"deleted": True, "lead_id": lead_id.strip()}


def list_team_users(client: AntLeadsClient) -> dict:
    """Return team usernames/responsible names."""
    return client.list_team_users()


def get_lead_stats(client: AntLeadsClient) -> dict:
    """Return aggregate lead statistics."""
    return client.get_stats()


def list_companies(client: AntLeadsClient) -> dict:
    """List companies with contact and touch counts."""
    return client.list_companies()


def get_company(client: AntLeadsClient, company_id: str) -> dict:
    """Return a company with contacts and consolidated touch timeline."""
    if not company_id or not company_id.strip():
        raise ValueError("company_id is required")
    company = client.get_company(company_id.strip())
    if isinstance(company, dict) and "timeline" in company:
        company = {**company, "touches": company["timeline"]}
    return company


def create_company(
    client: AntLeadsClient,
    name: str,
    sector: str | None = None,
    city: str | None = None,
    site: str | None = None,
    stage: str = "new",
    owner: str | None = None,
    estimated_value: float | None = None,
    next_action_date: str | None = None,
    next_message: str | None = None,
    next_touch_date: str | None = None,
    archived_at: str | None = None,
) -> dict:
    """Create a company with company-owned negotiation fields."""
    if not name or not name.strip():
        raise ValueError("name is required")
    _validate_choice(stage, STAGES, "stage")
    if estimated_value is not None and estimated_value < 0:
        raise ValueError("estimated_value must be zero or greater")
    if next_message is not None and len(next_message) > 2000:
        raise ValueError("next_message must be at most 2000 characters")
    if owner is None:
        owner = get_acting_user()
    payload: dict = {"name": name.strip(), "stage": stage}
    for field, value in {
        "sector": sector,
        "city": city,
        "site": site,
        "owner": owner,
        "estimated_value": estimated_value,
        "next_message": next_message,
        "archived_at": archived_at,
    }.items():
        if value is not None:
            payload[field] = value
    for field, value in {
        "next_action_date": next_action_date,
        "next_touch_date": next_touch_date,
    }.items():
        if value is not None:
            payload[field] = _validate_date(value, field)
    if "archived_at" in payload and isinstance(payload["archived_at"], str):
        payload["archived_at"] = payload["archived_at"].strip() or None
    created = client.create_company(payload)
    return {"company": created}


def update_company(
    client: AntLeadsClient,
    company_id: str,
    name: str | None = None,
    sector: str | None = None,
    city: str | None = None,
    site: str | None = None,
    stage: str | None = None,
    owner: str | None = None,
    estimated_value: float | None = None,
    next_action_date: str | None = None,
    next_message: str | None = None,
    next_touch_date: str | None = None,
    archived_at: str | None = None,
) -> dict:
    """Update company fields; use empty string to clear dates/next_message/archived_at."""
    if not company_id or not company_id.strip():
        raise ValueError("company_id is required")
    _validate_choice(stage, STAGES, "stage")
    if estimated_value is not None and estimated_value < 0:
        raise ValueError("estimated_value must be zero or greater")
    if next_message is not None and len(next_message) > 2000:
        raise ValueError("next_message must be at most 2000 characters")
    updates: dict = {}
    for field, value in {
        "name": name.strip() if isinstance(name, str) else name,
        "sector": sector,
        "city": city,
        "site": site,
        "stage": stage,
        "owner": owner,
        "estimated_value": estimated_value,
        "next_message": next_message,
    }.items():
        if value is not None:
            updates[field] = value
    for field, value in {
        "next_action_date": next_action_date,
        "next_touch_date": next_touch_date,
    }.items():
        if value is not None:
            updates[field] = _validate_date(value, field)
    if archived_at is not None:
        updates["archived_at"] = str(archived_at).strip() or None
    if not updates:
        raise ValueError("No fields to update were provided")
    updated = client.update_company(company_id.strip(), updates)
    return {"company": updated}


def add_company_contact(
    client: AntLeadsClient,
    company_id: str,
    name: str,
    title: str | None = None,
    decision_role: str = "other",
    email: str | None = None,
    phone: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
    source: str = "other",
) -> dict:
    """Add a contact to a company."""
    if not company_id or not company_id.strip():
        raise ValueError("company_id is required")
    if not name or not name.strip():
        raise ValueError("name is required")
    _validate_choice(decision_role, DECISION_ROLES, "decision_role")
    _validate_choice(source, SOURCES, "source")
    payload: dict = {
        "name": name.strip(),
        "decision_role": decision_role,
        "source": source,
        "tags": list(tags or []),
    }
    for field, value in {
        "title": title,
        "email": email,
        "phone": phone,
        "linkedin": normalize_linkedin_url(linkedin) if linkedin is not None else None,
        "site": site,
        "website": website,
        "aniversario": aniversario,
        "notes": notes,
    }.items():
        if value is not None:
            payload[field] = value
    created = client.add_company_contact(company_id.strip(), payload)
    return {"contact": created}


def update_company_contact(
    client: AntLeadsClient,
    company_id: str,
    contact_id: str,
    name: str | None = None,
    title: str | None = None,
    decision_role: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    linkedin: str | None = None,
    site: str | None = None,
    website: str | None = None,
    aniversario: str | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
) -> dict:
    """Update contact fields/decision role within a company."""
    if not company_id or not company_id.strip():
        raise ValueError("company_id is required")
    if not contact_id or not contact_id.strip():
        raise ValueError("contact_id is required")
    _validate_choice(decision_role, DECISION_ROLES, "decision_role")
    updates: dict = {}
    for field, value in {
        "name": name.strip() if isinstance(name, str) else name,
        "title": title,
        "decision_role": decision_role,
        "email": email,
        "phone": phone,
        "linkedin": normalize_linkedin_url(linkedin) if linkedin is not None else None,
        "site": site,
        "website": website,
        "aniversario": aniversario,
        "notes": notes,
        "tags": tags,
    }.items():
        if value is not None:
            updates[field] = value
    if not updates:
        raise ValueError("No fields to update were provided")
    updated = client.update_company_contact(company_id.strip(), contact_id.strip(), updates)
    return {"contact": updated}


def add_company_touch(
    client: AntLeadsClient,
    company_id: str,
    channel: str,
    text: str,
    contact_id: str | None = None,
    date: str | None = None,
    summary: str | None = None,
) -> dict:
    """Append a touch to a company timeline; author comes from acting API key user."""
    if not company_id or not company_id.strip():
        raise ValueError("company_id is required")
    _validate_choice(channel, COMPANY_TOUCH_CHANNELS, "channel")
    text_value = str(text or "").strip()
    summary_value = str(summary).strip() if summary is not None else None
    if not text_value and not summary_value:
        raise ValueError("text or summary is required")
    payload: dict = {"channel": channel, "text": text_value}
    if contact_id is not None:
        if not contact_id.strip():
            raise ValueError("contact_id cannot be empty")
        payload["contact_id"] = contact_id.strip()
    if date is not None:
        payload["date"] = _validate_date(date, "date")
    if summary_value:
        payload["summary"] = summary_value
    author = get_acting_user()
    if author:
        payload["author"] = author
    created = client.add_company_touch(company_id.strip(), payload)
    return {"touch": created}


def list_lead_options() -> dict:
    """Return valid values and field hints for lead/company tools."""
    return {
        "stages": STAGES,
        "sources": SOURCES,
        "interaction_types": INTERACTION_TYPES,
        "touch_channels": TOUCH_CHANNELS,
        "decision_roles": DECISION_ROLES,
        "notes": {
            "stages": "lost includes archived, non-responsive leads and lost deals",
            "score": "integer from 0 to 100",
            "next_action_date": "YYYY-MM-DD or empty string to clear",
            "next_message": "draft/guidance for the next outreach, max 2000 chars",
            "linkedin": "LinkedIn profile URL in contact_info.linkedin (normalized https://www.linkedin.com/...)",
            "site": "company website URL in contact_info.site",
            "website": "company website URL in contact_info.website (alias for site)",
            "aniversario": "short birthday text in contact_info.aniversario, e.g. '16 de outubro'",
            "proximaMensagem": "next outreach draft; alias next_message, max 2000 chars",
            "touches": "list of {type/channel, date, summary, text} appended to lead history",
            "owner": "team user or responsible name already used in uPlay Leads",
            "tags": "list of strings",
            "decision_role": "one of decision_maker, influencer, user, other",
            "companies": "company negotiation fields are canonical; linked lead stage/owner/value/next action/next message are mirrored automatically",
            "company_touch_channels": "linkedin, linkedin_inmail, email, whatsapp, phone, meeting",
        },
    }
