"""Schemas for company-owned negotiation fields, contacts and touches."""

from datetime import datetime, timezone
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from packages.core.models.lead import (
    DecisionRole,
    InteractionType,
    LeadSource,
    LeadStage,
)
from packages.core.models.linkedin import canonical_linkedin_company_url
from packages.core.schemas.lead import validate_iso_date


def _parse_archived_at(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("archived_at must be an ISO date/datetime") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


class CompanyCreateRequest(BaseModel):
    """Create a company and its negotiation fields."""

    name: str = Field(min_length=1, max_length=255)
    sector: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    site: str | None = Field(default=None, max_length=500)
    linkedin: str | None = Field(default=None, max_length=500)
    stage: LeadStage = LeadStage.NEW
    owner: str | None = Field(default=None, max_length=120)
    estimated_value: float | None = Field(default=None, ge=0)
    next_action_date: str | None = None
    next_message: str | None = Field(default=None, max_length=2000)
    next_touch_date: str | None = None
    archived_at: datetime | None = None

    @field_validator("linkedin", mode="after")
    @classmethod
    def normalize_linkedin(cls, value):
        return canonical_linkedin_company_url(value) if value else value

    @field_validator("next_action_date", mode="before")
    @classmethod
    def validate_next_action_date(cls, value):
        return validate_iso_date(value, "next_action_date")

    @field_validator("next_touch_date", mode="before")
    @classmethod
    def validate_next_touch_date(cls, value):
        return validate_iso_date(value, "next_touch_date")

    @field_validator("archived_at", mode="before")
    @classmethod
    def validate_archived_at(cls, value):
        return _parse_archived_at(value)


class CompanyUpdateRequest(BaseModel):
    """Partial update of company ownership/negotiation fields."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    sector: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    site: str | None = Field(default=None, max_length=500)
    linkedin: str | None = Field(default=None, max_length=500)
    stage: LeadStage | None = None
    owner: str | None = Field(default=None, max_length=120)
    estimated_value: float | None = Field(default=None, ge=0)
    next_action_date: str | None = None
    next_message: str | None = Field(default=None, max_length=2000)
    next_touch_date: str | None = None
    archived_at: datetime | None = None

    @field_validator("linkedin", mode="after")
    @classmethod
    def normalize_linkedin(cls, value):
        return canonical_linkedin_company_url(value) if value else value

    @field_validator("next_action_date", mode="before")
    @classmethod
    def validate_next_action_date(cls, value):
        return validate_iso_date(value, "next_action_date")

    @field_validator("next_touch_date", mode="before")
    @classmethod
    def validate_next_touch_date(cls, value):
        return validate_iso_date(value, "next_touch_date")

    @field_validator("archived_at", mode="before")
    @classmethod
    def validate_archived_at(cls, value):
        return _parse_archived_at(value)


class CompanyContactCreateRequest(BaseModel):
    """Create a contact (lead) linked to a company."""

    name: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    decision_role: DecisionRole = DecisionRole.OTHER
    email: str | None = None
    phone: str | None = None
    linkedin: str | None = None
    site: str | None = None
    website: str | None = None
    aniversario: str | None = None
    notes: str | None = None
    tags: list[str] = Field(default_factory=list)
    source: LeadSource = LeadSource.OTHER


class CompanyContactUpdateRequest(BaseModel):
    """Partial update of a company contact."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    decision_role: DecisionRole | None = None
    email: str | None = None
    phone: str | None = None
    linkedin: str | None = None
    site: str | None = None
    website: str | None = None
    aniversario: str | None = None
    notes: str | None = None
    tags: list[str] | None = None


class TouchCreateRequest(BaseModel):
    """Create a touch in the company timeline, optionally linked to a contact."""

    model_config = ConfigDict(populate_by_name=True)

    channel: InteractionType = Field(validation_alias=AliasChoices("channel", "type", "canal"))
    contact_id: UUID | None = Field(
        default=None,
        validation_alias=AliasChoices("contact_id", "contactId", "lead_id"),
    )
    date: str | None = None
    summary: str | None = None
    text: str = Field(default="", max_length=4000)
    author: str | None = Field(default=None, max_length=120)

    @field_validator("date", mode="before")
    @classmethod
    def validate_date(cls, value):
        return validate_iso_date(value, "date")
