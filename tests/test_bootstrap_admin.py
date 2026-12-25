"""Tests for admin bootstrap CLI and forced password-change flag."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.api.cli import create_admin
from apps.api.database import Base
from apps.api.models import UserORM
from apps.api.routes.auth import user_to_dict
from apps.api.security import verify_password


@pytest.mark.asyncio
async def test_create_admin_has_no_default_password_and_requires_change():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        user = await create_admin(session, "  Admin ", "bootstrap-strong-pass")
        assert user.username == "admin"
        assert user.is_admin is True
        assert user.must_change_password is True
        assert verify_password("bootstrap-strong-pass", user.password_hash)
        payload = user_to_dict(user)
        assert payload["must_change_password"] is True
        assert "password_hash" not in payload

        with pytest.raises(ValueError):
            await create_admin(session, "admin", "another-password")
        with pytest.raises(ValueError):
            await create_admin(session, "other", "short")

        count = await session.execute(select(func.count()).select_from(UserORM))
        assert count.scalar_one() == 1

    await engine.dispose()


def test_no_initial_password_setting_exists():
    from apps.api.config import Settings

    assert "INITIAL_PASSWORD" not in Settings.model_fields
    assert "INITIAL_USERNAME" not in Settings.model_fields
