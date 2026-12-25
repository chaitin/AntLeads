"""Shared LinkedIn integration primitives (degrees, URLs, action enums)."""

from __future__ import annotations

import re
from enum import Enum
from urllib.parse import urlsplit, urlunsplit

DEGREE_FIRST = "1st"
DEGREE_SECOND = "2nd"
DEGREE_THIRD = "3rd+"
VALID_DEGREES = {DEGREE_FIRST, DEGREE_SECOND, DEGREE_THIRD}

_FIRST_DEGREE_PATTERNS = (
    re.compile(r"(?<!\d)1\s*(?:st|º|°|er)(?![a-z0-9])"),
    re.compile(r"(?<!\d)1\s*[º°]?\s*grau"),
    re.compile(r"(?<!\d)1\s*[º°]?\s*degree"),
    re.compile(r"\bprimeiro\s+grau\b"),
)
_SECOND_DEGREE_PATTERNS = (
    re.compile(r"(?<!\d)2\s*(?:nd|º|°|e)(?![a-z0-9])"),
    re.compile(r"(?<!\d)2\s*[º°]?\s*grau"),
    re.compile(r"(?<!\d)2\s*[º°]?\s*degree"),
    re.compile(r"\bsegundo\s+grau\b"),
)
_THIRD_DEGREE_PATTERNS = (
    re.compile(r"(?<!\d)3\s*(?:rd|º|°|e)(?:\+)?(?![a-z0-9])"),
    re.compile(r"(?<!\d)3\s*[º°]?\s*grau(?:\s*\+)?", re.IGNORECASE),
    re.compile(r"(?<!\d)3\s*[º°]?\s*degree"),
    re.compile(r"\bterceiro\s+grau\b"),
)


class LinkedInActionType(str, Enum):
    """Operations the browser extension may execute."""

    MESSAGE = "message"
    INVITE = "invite"
    VERIFY = "verify"


class LinkedInActionStatus(str, Enum):
    """Lifecycle of a queued LinkedIn action."""

    PENDING_APPROVAL = "pending_approval"
    QUEUED = "queued"
    EXECUTING = "executing"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class LinkedInMessageDirection(str, Enum):
    """Direction of a synced LinkedIn message."""

    INBOUND = "inbound"
    OUTBOUND = "outbound"


class LinkedInCandidateStatus(str, Enum):
    """Lifecycle of a discovered profile waiting for review."""

    NEW = "new"
    IMPORTED = "imported"
    DISMISSED = "dismissed"


def normalize_connection_degree(value: str | None) -> str | None:
    """Normalize locale variants ("1st", "1º grau", "1er") to 1st/2nd/3rd+."""
    if value is None:
        return None
    raw = str(value).strip().casefold()
    if not raw:
        return None
    if raw in VALID_DEGREES:
        return raw
    if any(pattern.search(raw) for pattern in _FIRST_DEGREE_PATTERNS):
        return DEGREE_FIRST
    if any(pattern.search(raw) for pattern in _SECOND_DEGREE_PATTERNS):
        return DEGREE_SECOND
    if any(pattern.search(raw) for pattern in _THIRD_DEGREE_PATTERNS):
        return DEGREE_THIRD
    return None


def is_first_degree_connection(degree: str | None) -> bool:
    """Return True only when the value is a verified first-degree connection."""
    return normalize_connection_degree(degree) == DEGREE_FIRST


def canonical_linkedin_profile_url(value: str | None) -> str | None:
    """Return https://www.linkedin.com/in/<slug> without query or trailing slash."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    candidate = raw if re.match(r"^https?://", raw, re.IGNORECASE) else f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return raw
    host = (parsed.hostname or "").lower()
    if host in {"linkedin.com", "www.linkedin.com"}:
        path = parsed.path.rstrip("/")
        return urlunsplit(("https", "www.linkedin.com", path, "", ""))
    return urlunsplit(
        (parsed.scheme.lower() or "https", parsed.netloc, parsed.path.rstrip("/"), "", "")
    )


def canonical_linkedin_company_url(value: str | None) -> str | None:
    """Return https://www.linkedin.com/company/<slug> without query or trailing slash."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    candidate = raw if re.match(r"^https?://", raw, re.IGNORECASE) else f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return raw
    host = (parsed.hostname or "").lower()
    if host in {"linkedin.com", "www.linkedin.com"}:
        match = re.search(r"/company/([^/?#]+)", parsed.path, re.IGNORECASE)
        if match:
            return f"https://www.linkedin.com/company/{match.group(1)}"
        return urlunsplit(("https", "www.linkedin.com", parsed.path.rstrip("/"), "", ""))
    return urlunsplit(
        (parsed.scheme.lower() or "https", parsed.netloc, parsed.path.rstrip("/"), "", "")
    )


def linkedin_profile_key(value: str | None) -> str | None:
    """Case-insensitive key used to match leads with synced conversations."""
    canonical = canonical_linkedin_profile_url(value)
    return canonical.casefold() if canonical else None


def thread_key_from_url(value: str | None) -> str | None:
    """Extract a stable key from a LinkedIn messaging thread URL."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = urlsplit(raw if re.match(r"^https?://", raw, re.IGNORECASE) else f"https://{raw}")
    except ValueError:
        return None
    match = re.search(r"/messaging/thread/([^/?#]+)", parsed.path)
    if match:
        return f"thread:{match.group(1)}"
    return None
