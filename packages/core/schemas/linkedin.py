"""Schemas for the LinkedIn browser-bridge integration."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from packages.core.models.linkedin import (
    LinkedInActionType,
    LinkedInMessageDirection,
    canonical_linkedin_company_url,
    canonical_linkedin_profile_url,
    normalize_connection_degree,
)


class LinkedInHeartbeatRequest(BaseModel):
    """Browser extension presence payload."""

    extension_version: str | None = Field(default=None, max_length=40)
    browser: str | None = Field(default=None, max_length=120)
    page: str | None = Field(default=None, max_length=200)


class LinkedInMessageInput(BaseModel):
    """One message extracted from a LinkedIn thread."""

    external_id: str | None = Field(default=None, max_length=255)
    direction: LinkedInMessageDirection
    sender_name: str | None = Field(default=None, max_length=200)
    sender_linkedin_url: str | None = Field(default=None, max_length=500)
    text: str = Field(default="", max_length=20000)
    sent_at: datetime | None = None

    @field_validator("sender_linkedin_url", mode="after")
    @classmethod
    def canonicalize_sender_url(cls, value):
        return canonical_linkedin_profile_url(value) if value else value


class LinkedInConversationSync(BaseModel):
    """A thread snapshot sent by the browser extension."""

    thread_key: str | None = Field(default=None, max_length=255)
    thread_url: str | None = Field(default=None, max_length=500)
    participant_name: str = Field(default="", max_length=200)
    participant_linkedin_url: str | None = Field(default=None, max_length=500)
    connection_degree: str | None = Field(default=None, max_length=30)
    unread_count: int | None = Field(default=None, ge=0, le=10000)
    last_message_at: datetime | None = None
    messages: list[LinkedInMessageInput] = Field(default_factory=list, max_length=500)

    @field_validator("participant_linkedin_url", mode="after")
    @classmethod
    def canonicalize_participant_url(cls, value):
        return canonical_linkedin_profile_url(value) if value else value

    @field_validator("connection_degree", mode="after")
    @classmethod
    def normalize_degree(cls, value):
        return normalize_connection_degree(value) if value else value


class LinkedInSyncRequest(BaseModel):
    """Batch sync of conversations observed in the user's logged-in browser."""

    conversations: list[LinkedInConversationSync] = Field(..., min_length=1, max_length=100)
    observed_at: datetime | None = None
    client_sync_id: str | None = Field(default=None, max_length=64)


class LinkedInSyncResponse(BaseModel):
    conversations_created: int = 0
    conversations_updated: int = 0
    messages_created: int = 0
    messages_skipped: int = 0
    leads_created: int = 0
    leads_linked: int = 0
    touches_created: int = 0


class LinkedInActionCreateRequest(BaseModel):
    """Queue a message, connection invite or profile verification."""

    action_type: LinkedInActionType
    lead_id: UUID | None = None
    conversation_id: UUID | None = None
    message: str | None = Field(default=None, max_length=8000)
    note: str | None = Field(default=None, max_length=300)
    auto_approve: bool = False
    idempotency_key: str | None = Field(default=None, max_length=160)


class LinkedInActionResult(BaseModel):
    """Execution result reported by the browser extension."""

    status: Literal["done", "failed", "blocked"]
    external_message_id: str | None = Field(default=None, max_length=255)
    sent_at: datetime | None = None
    connection_degree: str | None = Field(default=None, max_length=30)
    detail: str | None = Field(default=None, max_length=2000)
    thread_url: str | None = Field(default=None, max_length=500)
    thread_key: str | None = Field(default=None, max_length=255)

    @field_validator("connection_degree", mode="after")
    @classmethod
    def normalize_degree(cls, value):
        return normalize_connection_degree(value) if value else value


class LinkedInDiscoveryProfile(BaseModel):
    """Profile card captured from a LinkedIn people search."""

    name: str = Field(..., min_length=1, max_length=200)
    linkedin_url: str = Field(..., min_length=5, max_length=500)
    headline: str | None = Field(default=None, max_length=500)
    company: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    connection_degree: str | None = Field(default=None, max_length=30)
    mutual_connections: str | None = Field(default=None, max_length=120)
    source_query: str | None = Field(default=None, max_length=300)

    @field_validator("linkedin_url", mode="after")
    @classmethod
    def canonicalize_url(cls, value):
        canonical = canonical_linkedin_profile_url(value)
        if not canonical or "linkedin.com/" not in canonical:
            raise ValueError("linkedin_url must be a LinkedIn profile URL")
        return canonical

    @field_validator("connection_degree", mode="after")
    @classmethod
    def normalize_degree(cls, value):
        return normalize_connection_degree(value) if value else value


class LinkedInDiscoveryRequest(BaseModel):
    """Batch of discovered profiles."""

    profiles: list[LinkedInDiscoveryProfile] = Field(..., min_length=1, max_length=200)
    source_query: str | None = Field(default=None, max_length=300)


class LinkedInDiscoveryResponse(BaseModel):
    created: int = 0
    updated: int = 0
    duplicates: int = 0


class LinkedInCandidateInviteRequest(BaseModel):
    """Import a discovered profile and queue a connection invite."""

    note: str | None = Field(default=None, max_length=300)
    auto_approve: bool = False

class LinkedInProfileContactRequest(BaseModel):
    """Contact details visible in a LinkedIn profile's Contact info modal."""

    profile_url: str = Field(..., min_length=5, max_length=500)
    lead_id: UUID | None = None
    name: str | None = Field(default=None, max_length=200)
    headline: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=120)
    emails: list[str] = Field(default_factory=list, max_length=20)
    phones: list[str] = Field(default_factory=list, max_length=20)
    websites: list[str] = Field(default_factory=list, max_length=20)
    address: str | None = Field(default=None, max_length=500)
    aniversario: str | None = Field(default=None, max_length=80)
    linkedin_connected_at: str | None = Field(default=None, max_length=40)
    connection_degree: str | None = Field(default=None, max_length=30)
    apply: bool = False
    only_missing: bool = False

    @field_validator("connection_degree", mode="after")
    @classmethod
    def normalize_degree(cls, value):
        return normalize_connection_degree(value) if value else value

    @field_validator("profile_url", mode="after")
    @classmethod
    def canonicalize_profile_url(cls, value):
        canonical = canonical_linkedin_profile_url(value)
        if not canonical or "/in/" not in canonical or "linkedin.com/" not in canonical:
            raise ValueError("profile_url must be a LinkedIn profile URL")
        return canonical


class LinkedInProfileContactField(BaseModel):
    field: str
    label: str
    current: str | None = None
    captured: str | None = None
    changed: bool = False


class LinkedInProfileContactResponse(BaseModel):
    matched: bool
    lead_id: str | None = None
    lead_name: str | None = None
    profile_url: str
    fields: list[LinkedInProfileContactField] = Field(default_factory=list)
    captured: dict = Field(default_factory=dict)
    applied: bool = False
    skipped: bool = False
    updated_fields: list[str] = Field(default_factory=list)
    detail: str | None = None


class LinkedInCompanyProfileRequest(BaseModel):
    """Company details captured from a LinkedIn company page."""

    company_id: UUID | None = None
    name: str | None = Field(default=None, max_length=255)
    linkedin: str | None = Field(default=None, max_length=500)
    sector: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    site: str | None = Field(default=None, max_length=500)
    apply: bool = True

    @field_validator("linkedin", mode="after")
    @classmethod
    def canonicalize_linkedin(cls, value):
        return canonical_linkedin_company_url(value) if value else value


class LinkedInCompanyProfileField(BaseModel):
    field: str
    label: str
    current: str | None = None
    captured: str | None = None
    changed: bool = False


class LinkedInCompanyProfileResponse(BaseModel):
    matched: bool
    company_id: str | None = None
    company_name: str | None = None
    linkedin: str | None = None
    fields: list[LinkedInCompanyProfileField] = Field(default_factory=list)
    captured: dict = Field(default_factory=dict)
    applied: bool = False
    updated_fields: list[str] = Field(default_factory=list)
    detail: str | None = None


class LinkedInSettingsUpdate(BaseModel):
    """Per-user LinkedIn integration settings."""

    enabled: bool | None = None
    auto_send: bool | None = None
    auto_qualify_on_reply: bool | None = None
    auto_create_leads: bool | None = None
    only_network: bool | None = None
    daily_message_limit: int | None = Field(default=None, ge=1, le=200)
    daily_invite_limit: int | None = Field(default=None, ge=1, le=100)
    min_interval_seconds: int | None = Field(default=None, ge=0, le=3600)


class LinkedInConversationResponse(BaseModel):
    """Conversation summary returned by the API."""

    id: str
    thread_key: str
    thread_url: str | None = None
    participant_name: str
    participant_linkedin_url: str | None = None
    connection_degree: str | None = None
    is_network: bool = False
    unread_count: int = 0
    last_message_at: datetime | None = None
    last_message_preview: str | None = None
    lead_id: str | None = None
    lead_name: str | None = None
    lead_stage: str | None = None
    messages: list[dict] = Field(default_factory=list)
