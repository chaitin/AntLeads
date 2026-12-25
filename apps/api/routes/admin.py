"""Admin user management API endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import UserORM
from apps.api.routes.auth import MIN_PASSWORD_LENGTH, user_to_dict
from apps.api.security import hash_password

router = APIRouter()


class CreateUserRequest(BaseModel):
    """Create user request payload."""

    username: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH)
    is_admin: bool = False


class UpdateUserRequest(BaseModel):
    """Update user request payload."""

    password: str | None = Field(default=None, min_length=MIN_PASSWORD_LENGTH)
    is_active: bool | None = None
    is_admin: bool | None = None


def serialize_admin_user(user: UserORM) -> dict:
    """Serialize a user for the admin listing."""
    data = user_to_dict(user)
    data["is_active"] = bool(user.is_active)
    data["created_at"] = user.created_at.isoformat() if user.created_at else None
    return data


async def require_admin(request: Request, db: AsyncSession = Depends(get_db)) -> UserORM:
    """Dependency: current user must be an active admin."""
    user_id: str | None = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    user = await db.get(UserORM, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user


async def count_other_active_admins(db: AsyncSession, exclude_id: str) -> int:
    """Count active admins excluding the given user id."""
    result = await db.execute(
        select(func.count(UserORM.id)).where(
            UserORM.is_admin.is_(True),
            UserORM.is_active.is_(True),
            UserORM.id != exclude_id,
        )
    )
    return int(result.scalar_one())


@router.get("/users")
async def list_users(
    db: AsyncSession = Depends(get_db),
    _admin: UserORM = Depends(require_admin),
):
    """List all users."""
    result = await db.execute(select(UserORM).order_by(UserORM.username))
    users = result.scalars().all()
    return {"users": [serialize_admin_user(user) for user in users]}


@router.post("/users", status_code=201)
async def create_user(
    payload: CreateUserRequest,
    db: AsyncSession = Depends(get_db),
    _admin: UserORM = Depends(require_admin),
):
    """Create a new user."""
    username = payload.username.strip().lower()
    existing = await db.execute(select(UserORM).where(func.lower(UserORM.username) == username))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Username already exists")

    user = UserORM(
        username=username,
        password_hash=hash_password(payload.password),
        is_admin=payload.is_admin,
        must_change_password=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return {"user": serialize_admin_user(user)}


@router.patch("/users/{user_id}")
async def update_user(
    user_id: str,
    payload: UpdateUserRequest,
    db: AsyncSession = Depends(get_db),
    admin: UserORM = Depends(require_admin),
):
    """Update a user (password reset, active status or admin role)."""
    user = await db.get(UserORM, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    is_self = str(user.id) == str(admin.id)

    if payload.is_admin is False and user.is_admin:
        if is_self:
            raise HTTPException(
                status_code=400, detail="You cannot remove your own admin privileges"
            )
        if await count_other_active_admins(db, str(user.id)) == 0:
            raise HTTPException(status_code=400, detail="At least one admin is required")
        user.is_admin = False

    if payload.is_admin is True:
        user.is_admin = True

    if payload.is_active is False:
        if is_self:
            raise HTTPException(status_code=400, detail="You cannot deactivate your own account")
        if user.is_admin and await count_other_active_admins(db, str(user.id)) == 0:
            raise HTTPException(status_code=400, detail="At least one active admin is required")
        user.is_active = False

    if payload.is_active is True:
        user.is_active = True

    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
        user.must_change_password = True

    await db.commit()
    await db.refresh(user)
    return {"user": serialize_admin_user(user)}


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    admin: UserORM = Depends(require_admin),
):
    """Delete a user."""
    user = await db.get(UserORM, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if str(user.id) == str(admin.id):
        raise HTTPException(status_code=400, detail="You cannot delete your own account")

    if user.is_admin and await count_other_active_admins(db, str(user.id)) == 0:
        raise HTTPException(status_code=400, detail="At least one active admin is required")

    await db.delete(user)
    await db.commit()
    return {"success": True}
