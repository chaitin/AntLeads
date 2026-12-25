"""Interface settings API endpoints."""

import base64
import binascii
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import AppSettingsORM

router = APIRouter()

ALLOWED_THEMES = {"light", "dark"}
ALLOWED_LANGUAGES = {"en", "pt", "es"}
MAX_LOGO_BYTES = 512 * 1024  # 512 KB
LOGO_DATA_URL_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,(.+)$", re.DOTALL)
LOGO_MAGIC_BYTES = {
    "png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "webp": lambda data: len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
}


class SettingsUpdateRequest(BaseModel):
    """Partial update payload for interface settings."""

    logo_data_url: str | None = None
    theme: str | None = None
    language: str | None = None


def serialize_settings(settings: AppSettingsORM) -> dict:
    """Serialize settings for the frontend."""
    return {
        "logo_data_url": settings.logo_data_url,
        "theme": settings.theme,
        "language": settings.language,
    }


async def get_or_create_settings(db: AsyncSession) -> AppSettingsORM:
    """Return the singleton settings row, creating defaults if needed."""
    settings = await db.get(AppSettingsORM, 1)
    if settings is None:
        settings = AppSettingsORM(id=1, theme="light", language="en", logo_data_url=None)
        db.add(settings)
        await db.commit()
        await db.refresh(settings)
    return settings


def validate_logo_data_url(data_url: str) -> str:
    """Validate logo data URL format, size and magic bytes."""
    match = LOGO_DATA_URL_RE.match(data_url)
    if not match:
        raise HTTPException(
            status_code=400, detail="Logo must be a PNG, JPG or WebP base64 data URL"
        )

    image_type = match.group(1)
    encoded = match.group(2)
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=400, detail="Invalid logo encoding") from None

    if not raw:
        raise HTTPException(status_code=400, detail="Logo file is empty")
    if len(raw) > MAX_LOGO_BYTES:
        raise HTTPException(status_code=400, detail="Logo exceeds the 512 KB limit")
    if not LOGO_MAGIC_BYTES[image_type](raw):
        raise HTTPException(status_code=400, detail="Logo content does not match its format")

    return data_url


@router.get("")
async def read_settings(db: AsyncSession = Depends(get_db)):
    """Get current interface settings (public so login page uses saved branding)."""
    settings = await get_or_create_settings(db)
    return serialize_settings(settings)


@router.patch("")
async def update_settings(
    payload: SettingsUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    """Update interface settings (requires an authenticated session)."""
    settings = await get_or_create_settings(db)
    provided = payload.model_fields_set

    if "theme" in provided:
        if payload.theme not in ALLOWED_THEMES:
            raise HTTPException(status_code=400, detail="Theme must be light or dark")
        settings.theme = payload.theme

    if "language" in provided:
        if payload.language not in ALLOWED_LANGUAGES:
            raise HTTPException(status_code=400, detail="Language must be en, pt or es")
        settings.language = payload.language

    if "logo_data_url" in provided:
        settings.logo_data_url = (
            validate_logo_data_url(payload.logo_data_url) if payload.logo_data_url else None
        )

    await db.commit()
    await db.refresh(settings)
    return serialize_settings(settings)
