"""Lead API schemas."""

from datetime import date, datetime
from uuid import UUID

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field, field_validator

from packages.core.models.lead import (
    ContactInfo,
    DecisionRole,
    InteractionType,
    LeadInteraction,
    LeadPriority,
    LeadSource,
    LeadStage,
)


def validate_iso_date(value, field_name: str = "date") -> str | None:
    """Accept empty/None or a strict YYYY-MM-DD calendar date."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise ValueError(f"{field_name} must be YYYY-MM-DD")
    return text


class TouchInput(BaseModel):
    """Touch/interaction input accepting canonical and Portuguese field aliases."""

    model_config = ConfigDict(populate_by_name=True)

    type: InteractionType = Field(validation_alias=AliasChoices("type", "channel", "canal"))
    date: str | None = Field(default=None, validation_alias=AliasChoices("date", "data"))
    summary: str | None = Field(default=None, validation_alias=AliasChoices("summary", "resumo"))
    text: str = Field(default="", max_length=4000, validation_alias=AliasChoices("text", "texto"))
    author: str | None = Field(default=None, max_length=120)

    @field_validator("date", mode="before")
    @classmethod
    def validate_date(cls, value):
        return validate_iso_date(value, "date")


class LeadCreateRequest(BaseModel):
    """Request schema for creating a new lead."""

    name: str = Field(..., min_length=1, max_length=200)
    source: LeadSource
    stage: LeadStage | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    contact_info: ContactInfo = Field(default_factory=ContactInfo)
    tags: list[str] = Field(default_factory=list)
    product_interest: str | None = None
    estimated_value: float | None = Field(default=None, ge=0)
    notes: str | None = None
    owner: str | None = None
    decision_role: DecisionRole = DecisionRole.OTHER
    next_action_date: str | None = None
    next_message: str | None = Field(
        default=None,
        max_length=2000,
        validation_alias=AliasChoices("next_message", "proxima_mensagem", "proximaMensagem"),
    )
    touches: list[TouchInput] | None = Field(
        default=None, validation_alias=AliasChoices("touches", "toques")
    )

    # Source tracking
    utm_source: str | None = None
    utm_medium: str | None = None
    utm_campaign: str | None = None
    referrer_url: str | None = None

    @field_validator("next_action_date", mode="before")
    @classmethod
    def validate_next_action_date(cls, value):
        return validate_iso_date(value, "next_action_date")


class LeadUpdateRequest(BaseModel):
    """Request schema for updating a lead."""

    name: str | None = Field(None, min_length=1, max_length=200)
    source: LeadSource | None = None
    stage: LeadStage | None = None
    priority: LeadPriority | None = None
    score: int | None = Field(None, ge=0, le=100)
    contact_info: ContactInfo | None = None
    tags: list[str] | None = None
    product_interest: str | None = None
    estimated_value: float | None = Field(None, ge=0)
    notes: str | None = None
    owner: str | None = None
    decision_role: DecisionRole | None = None
    next_action_date: str | None = None
    next_message: str | None = Field(
        default=None,
        max_length=2000,
        validation_alias=AliasChoices("next_message", "proxima_mensagem", "proximaMensagem"),
    )
    touches: list[TouchInput] | None = Field(
        default=None, validation_alias=AliasChoices("touches", "toques")
    )
    assigned_to: UUID | None = None

    @field_validator("next_action_date", mode="before")
    @classmethod
    def validate_update_next_action_date(cls, value):
        return validate_iso_date(value, "next_action_date")


class LeadResponse(BaseModel):
    """Response schema for lead data."""

    id: UUID
    company_id: UUID | None = None
    decision_role: DecisionRole = DecisionRole.OTHER
    name: str
    source: LeadSource
    stage: LeadStage
    priority: LeadPriority
    score: int
    contact_info: ContactInfo
    tags: list[str]
    product_interest: str | None
    estimated_value: float | None
    notes: str | None
    owner: str | None = None
    next_action_date: str | None = None
    next_message: str | None = None
    interactions: list[LeadInteraction] = Field(default_factory=list)
    utm_source: str | None
    utm_medium: str | None
    utm_campaign: str | None
    referrer_url: str | None
    assigned_to: UUID | None
    created_at: datetime
    updated_at: datetime
    contacted_at: datetime | None
    closed_at: datetime | None

    @computed_field
    @property
    def proximaMensagem(self) -> str | None:
        return self.next_message


class InteractionCreateRequest(BaseModel):
    """Request schema for adding a touch/interaction to a lead."""

    model_config = ConfigDict(populate_by_name=True)

    type: InteractionType = Field(validation_alias=AliasChoices("type", "channel", "canal"))
    text: str = Field(default="", max_length=4000, validation_alias=AliasChoices("text", "texto"))
    date: str | None = Field(default=None, validation_alias=AliasChoices("date", "data"))
    summary: str | None = Field(default=None, validation_alias=AliasChoices("summary", "resumo"))
    author: str | None = Field(default=None, max_length=120)

    @field_validator("date", mode="before")
    @classmethod
    def validate_date(cls, value):
        return validate_iso_date(value, "date")


class LeadListResponse(BaseModel):
    """Response schema for paginated lead list."""

    leads: list[LeadResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class LeadImportRequest(BaseModel):
    """Request schema for bulk lead import."""

    leads: list[LeadCreateRequest] = Field(..., min_length=1, max_length=1000)
    source: LeadSource = LeadSource.IMPORT


class LeadImportResponse(BaseModel):
    """Response schema for bulk import result."""

    total: int
    successful: int
    failed: int
    errors: list[dict] = Field(default_factory=list)


class LeadStatsResponse(BaseModel):
    """Response schema for lead statistics."""

    total_leads: int
    by_stage: dict[str, int]
    by_source: dict[str, int]
    by_priority: dict[str, int]
    average_score: float
    total_estimated_value: float
