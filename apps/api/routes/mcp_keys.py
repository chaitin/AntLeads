"""Individual MCP API key management endpoints."""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import McpApiKeyORM, McpKeyUsageORM, UserORM
from apps.api.services.mcp_keys import (
    generate_api_token,
    hash_api_token,
    key_status,
    mcp_rate_limiter,
    normalize_scopes,
    scopes_as_text,
    scopes_from_text,
    token_display_prefix,
)

router = APIRouter()


class CreateKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=None, ge=0, le=3650)
    rate_limit_per_minute: int = Field(default=60, ge=1, le=1000)
    scopes: list[str] | None = None


class RotateKeyRequest(BaseModel):
    expires_in_days: int | None = Field(default=None, ge=0, le=3650)


class VerifyKeyRequest(BaseModel):
    token: str


def serialize_key(key: McpApiKeyORM, now: datetime | None = None) -> dict:
    now = now or datetime.utcnow()
    return {
        "id": str(key.id),
        "kid": str(key.id),
        "name": key.name,
        "prefix": key.token_prefix,
        "scopes": scopes_from_text(key.scopes),
        "rate_limit_per_minute": key.rate_limit_per_minute,
        "created_at": key.created_at.isoformat() if key.created_at else None,
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
        "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
        "revoked_at": key.revoked_at.isoformat() if key.revoked_at else None,
        "status": key_status(key.revoked_at, key.expires_at, now),
    }


async def get_session_user(request: Request, db: AsyncSession = Depends(get_db)) -> UserORM:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = await db.get(UserORM, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


async def get_owned_key(key_id: str, user: UserORM, db: AsyncSession) -> McpApiKeyORM:
    key = await db.get(McpApiKeyORM, key_id)
    if not key or str(key.user_id) != str(user.id):
        raise HTTPException(status_code=404, detail="API key not found")
    return key


@router.get("/keys")
async def list_keys(
    db: AsyncSession = Depends(get_db),
    user: UserORM = Depends(get_session_user),
):
    """List the current user's MCP API keys."""
    result = await db.execute(
        select(McpApiKeyORM)
        .where(McpApiKeyORM.user_id == str(user.id))
        .order_by(McpApiKeyORM.created_at.desc())
    )
    keys = result.scalars().all()
    return {"keys": [serialize_key(key) for key in keys]}


@router.post("/keys", status_code=201)
async def create_key(
    payload: CreateKeyRequest,
    db: AsyncSession = Depends(get_db),
    user: UserORM = Depends(get_session_user),
):
    """Create a new individual MCP API key. The plaintext token is returned only once."""
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Informe um nome para a chave.")
    try:
        scopes = normalize_scopes(payload.scopes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    now = datetime.utcnow()
    token = generate_api_token()
    key = McpApiKeyORM(
        user_id=str(user.id),
        name=name,
        token_hash=hash_api_token(token),
        token_prefix=token_display_prefix(token),
        scopes=scopes_as_text(scopes),
        rate_limit_per_minute=payload.rate_limit_per_minute,
        created_at=now,
        expires_at=(
            (now + timedelta(days=payload.expires_in_days)) if payload.expires_in_days else None
        ),
    )
    db.add(key)
    await db.commit()
    await db.refresh(key)
    return {"key": serialize_key(key), "token": token}


@router.post("/keys/{key_id}/rotate")
async def rotate_key(
    key_id: str,
    payload: RotateKeyRequest,
    db: AsyncSession = Depends(get_db),
    user: UserORM = Depends(get_session_user),
):
    """Replace the token of an existing key; the new token is returned only once."""
    key = await get_owned_key(key_id, user, db)
    if key.revoked_at is not None:
        raise HTTPException(
            status_code=400,
            detail="Esta chave foi revogada. Crie uma nova chave.",
        )
    now = datetime.utcnow()
    token = generate_api_token()
    key.token_hash = hash_api_token(token)
    key.token_prefix = token_display_prefix(token)
    key.last_used_at = None
    if payload.expires_in_days is not None:
        key.expires_at = now + timedelta(days=payload.expires_in_days)
    elif key.expires_at is not None and key.created_at is not None:
        lifetime = key.expires_at - key.created_at
        key.expires_at = now + lifetime
    await db.commit()
    await db.refresh(key)
    return {"key": serialize_key(key), "token": token}


@router.post("/keys/{key_id}/revoke")
async def revoke_key(
    key_id: str,
    db: AsyncSession = Depends(get_db),
    user: UserORM = Depends(get_session_user),
):
    """Revoke an existing MCP API key."""
    key = await get_owned_key(key_id, user, db)
    if key.revoked_at is None:
        key.revoked_at = datetime.utcnow()
        await db.commit()
        await db.refresh(key)
    return {"key": serialize_key(key)}


@router.delete("/keys/{key_id}")
async def delete_key(
    key_id: str,
    db: AsyncSession = Depends(get_db),
    user: UserORM = Depends(get_session_user),
):
    """Permanently delete one of the current user's MCP API keys."""
    key = await get_owned_key(key_id, user, db)
    await db.delete(key)
    await db.commit()
    return {"deleted": True, "id": key_id}


@router.post("/verify")
async def verify_key(
    payload: VerifyKeyRequest,
    db: AsyncSession = Depends(get_db),
):
    """Validate an individual MCP token, enforce expiry/rate limit and track last use."""
    token = (payload.token or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Invalid API key")
    result = await db.execute(
        select(McpApiKeyORM).where(McpApiKeyORM.token_hash == hash_api_token(token))
    )
    key = result.scalar_one_or_none()
    if key is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    now = datetime.utcnow()
    status = key_status(key.revoked_at, key.expires_at, now)
    if status == "revoked":
        raise HTTPException(status_code=401, detail="API key revoked")
    if status == "expired":
        raise HTTPException(status_code=401, detail="API key expired")

    if not mcp_rate_limiter.allow(str(key.id), key.rate_limit_per_minute):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Try again in a minute.",
        )

    key.last_used_at = now
    db.add(McpKeyUsageORM(key_id=str(key.id), used_at=now, action="verify"))
    await db.commit()
    user = await db.get(UserORM, key.user_id)
    return {
        "valid": True,
        "kid": str(key.id),
        "key_id": str(key.id),
        "name": key.name,
        "scopes": scopes_from_text(key.scopes),
        "user_id": str(key.user_id),
        "username": user.username if user else "",
        "rate_limit_per_minute": key.rate_limit_per_minute,
    }
