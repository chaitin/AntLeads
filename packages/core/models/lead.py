"""Lead-related business models."""

import re
from datetime import datetime
from enum import Enum
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from pydantic import BaseModel, Field, computed_field, field_validator

from packages.core.models.linkedin import normalize_connection_degree

_LINKEDIN_SCHEME = re.compile(r"^https?://", re.IGNORECASE)


def normalize_linkedin_url(value: str | None) -> str | None:
    """Accept linkedin.com/... or https://... and normalize to https://www.linkedin.com/..."""
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return ""
    candidate = raw if _LINKEDIN_SCHEME.match(raw) else f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
        hostname = (parsed.hostname or "").lower()
        if hostname in {"linkedin.com", "www.linkedin.com"}:
            port = f":{parsed.port}" if parsed.port else ""
            return urlunsplit(
                ("https", f"www.linkedin.com{port}", parsed.path, parsed.query, parsed.fragment)
            )
        scheme = "https" if parsed.scheme.lower() == "http" else (parsed.scheme.lower() or "https")
        if parsed.netloc:
            return urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment))
        return candidate
    except ValueError:
        return candidate


class ContactInfo(BaseModel):
    """Contact information for leads."""

    email: str | None = None
    phone: str | None = None
    company: str | None = None
    title: str | None = None
    website: str | None = None
    site: str | None = None
    linkedin: str | None = None
    linkedin_degree: str | None = None
    linkedin_connected_at: str | None = None
    aniversario: str | None = None
    conexao_sem_mensagem: str | None = None
    address: str | None = None
    city: str | None = None
    sector: str | None = None
    country: str | None = None

    @field_validator("linkedin", mode="before")
    @classmethod
    def normalize_linkedin(cls, value):
        if isinstance(value, str):
            return normalize_linkedin_url(value)
        return value

    @field_validator("linkedin_degree", mode="before")
    @classmethod
    def normalize_linkedin_degree(cls, value):
        if isinstance(value, str):
            return normalize_connection_degree(value)
        return value


class LeadSource(str, Enum):
    """Lead source enumeration."""

    WEB_FORM = "web_form"
    GOOGLE_ADS = "google_ads"
    META_ADS = "meta_ads"
    TIKTOK_ADS = "tiktok_ads"
    LANDING_PAGE = "landing_page"
    EVENT = "event"
    IMPORT = "import"
    REFERRAL = "referral"
    DIRECT = "direct"
    LINKEDIN = "linkedin"
    OTHER = "other"


class LeadStage(str, Enum):
    """Lead stage enumeration."""

    NEW = "new"
    CONTACTED = "contacted"
    QUALIFIED = "qualified"
    PROPOSAL = "proposal"
    WON = "won"
    LOST = "lost"


class LeadPriority(str, Enum):
    """Lead priority enumeration."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class DecisionRole(str, Enum):
    """Role of a contact in the buying decision."""

    DECISION_MAKER = "decision_maker"
    INFLUENCER = "influencer"
    USER = "user"
    OTHER = "other"


class InteractionType(str, Enum):
    """Lead interaction type enumeration."""

    CALL = "call"
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    LINKEDIN = "linkedin"
    LINKEDIN_INMAIL = "linkedin_inmail"
    PHONE = "phone"
    MEETING = "meeting"
    NOTE = "note"


class LeadInteraction(BaseModel):
    """A registered touch/interaction with a lead."""

    id: UUID | None = None
    type: InteractionType
    text: str = ""
    date: str
    summary: str | None = None
    author: str | None = None
    created_at: datetime | None = None


class Lead(BaseModel):
    """Lead business model (contact record linked to a company when available)."""

    id: UUID | None = None
    company_id: UUID | None = None
    decision_role: DecisionRole = DecisionRole.OTHER
    name: str
    source: LeadSource
    stage: LeadStage | None = LeadStage.NEW
    priority: LeadPriority | None = LeadPriority.MEDIUM
    score: int | None = 0
    contact_info: ContactInfo
    tags: list[str] = Field(default_factory=list)
    product_interest: str | None = None
    estimated_value: float | None = None
    notes: str | None = None
    owner: str | None = None
    next_action_date: str | None = None
    next_message: str | None = None
    interactions: list[LeadInteraction] = Field(default_factory=list)

    # Source tracking
    utm_source: str | None = None
    utm_medium: str | None = None
    utm_campaign: str | None = None
    referrer_url: str | None = None

    # Assignment
    assigned_to: UUID | None = None

    # Timestamps
    created_at: datetime | None = None
    updated_at: datetime | None = None
    contacted_at: datetime | None = None
    closed_at: datetime | None = None

    @computed_field
    @property
    def proximaMensagem(self) -> str | None:
        return self.next_message
