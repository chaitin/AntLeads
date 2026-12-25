"""Authentication API endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import UserORM
from apps.api.rate_limit import (
    LOGIN_IP_BUCKET,
    LOGIN_IP_LIMIT,
    LOGIN_USER_LIMIT,
    LOGIN_USERNAME_BUCKET,
    LOGIN_WINDOW_SECONDS,
    enforce_rate_limit,
    get_client_ip,
    reset_rate_limit,
)
from apps.api.security import hash_password, verify_password

router = APIRouter()

MIN_PASSWORD_LENGTH = 8


class LoginRequest(BaseModel):
    """Login request payload."""

    username: str = Field(max_length=150)
    password: str = Field(max_length=1024)


class ChangePasswordRequest(BaseModel):
    """Change own password request payload."""

    current_password: str
    new_password: str


def user_to_dict(user: UserORM) -> dict:
    """Serialize a user (never exposes the password hash)."""
    return {
        "id": str(user.id),
        "username": user.username,
        "is_admin": bool(user.is_admin),
        "must_change_password": bool(user.must_change_password),
    }


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Authenticate a user and start a session."""
    username = payload.username.strip().lower()
    enforce_rate_limit(
        LOGIN_IP_BUCKET,
        get_client_ip(request),
        LOGIN_IP_LIMIT,
        LOGIN_WINDOW_SECONDS,
    )
    enforce_rate_limit(
        LOGIN_USERNAME_BUCKET,
        username,
        LOGIN_USER_LIMIT,
        LOGIN_WINDOW_SECONDS,
    )

    result = await db.execute(select(UserORM).where(func.lower(UserORM.username) == username))
    user = result.scalar_one_or_none()

    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    reset_rate_limit(LOGIN_USERNAME_BUCKET, username)
    request.session["user_id"] = str(user.id)
    return {"user": user_to_dict(user)}


@router.post("/logout")
async def logout(request: Request):
    """End the current session."""
    request.session.clear()
    return {"success": True}


@router.get("/me")
async def get_me(request: Request, db: AsyncSession = Depends(get_db)):
    """Return the currently authenticated user."""
    user_id: str | None = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    user = await db.get(UserORM, user_id)
    if not user or not user.is_active:
        request.session.clear()
        raise HTTPException(status_code=401, detail="Not authenticated")

    return {"user": user_to_dict(user)}


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Change the password of the currently authenticated user."""
    user_id: str | None = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    user = await db.get(UserORM, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")

    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    if len(payload.new_password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"New password must be at least {MIN_PASSWORD_LENGTH} characters",
        )

    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=400,
            detail="New password must be different from the current password",
        )

    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    await db.commit()
    return {"success": True}
