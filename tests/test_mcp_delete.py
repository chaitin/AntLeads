"""Tests for deleting individual MCP API keys."""

import hashlib
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.api.database import Base
from apps.api.models import McpApiKeyORM, UserORM
from apps.api.routes.mcp_keys import delete_key
from apps.api.security import hash_password


@pytest.mark.asyncio
async def test_delete_key_removes_owned_key_and_rejects_other_user():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        owner = UserORM(
            username="owner",
            password_hash=hash_password("owner-test-password"),
            is_admin=False,
        )
        other = UserORM(
            username="other",
            password_hash=hash_password("other-test-password"),
            is_admin=False,
        )
        session.add_all([owner, other])
        await session.flush()
        key = McpApiKeyORM(
            id=str(uuid.uuid4()),
            user_id=str(owner.id),
            name="test-key",
            token_hash=hashlib.sha256(b"test-key-token").hexdigest(),
            token_prefix="adk_test",
        )
        other_key = McpApiKeyORM(
            id=str(uuid.uuid4()),
            user_id=str(other.id),
            name="other-key",
            token_hash=hashlib.sha256(b"other-key-token").hexdigest(),
            token_prefix="adk_other",
        )
        session.add_all([key, other_key])
        await session.commit()

        result = await delete_key(key.id, db=session, user=owner)
        assert result == {"deleted": True, "id": key.id}
        assert await session.get(McpApiKeyORM, key.id) is None

        with pytest.raises(HTTPException) as exc_info:
            await delete_key(other_key.id, db=session, user=owner)
        assert exc_info.value.status_code == 404
        assert await session.get(McpApiKeyORM, other_key.id) is not None

    await engine.dispose()
