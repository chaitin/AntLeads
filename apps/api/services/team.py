"""Team responsible helpers."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.models import UserORM


async def get_team_responsibles(db: AsyncSession) -> list[str]:
    """Return only active registered usernames."""
    result = await db.execute(
        select(UserORM.username).where(UserORM.is_active.is_(True)).order_by(UserORM.username)
    )
    return sorted(
        {str(name).strip() for name in result.scalars().all() if name and str(name).strip()}
    )
