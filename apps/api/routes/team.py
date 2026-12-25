"""Team listing endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.services.team import get_team_responsibles

router = APIRouter()


@router.get("/users")
async def list_team_users(db: AsyncSession = Depends(get_db)):
    """List active team usernames and existing lead owners."""
    return {"users": await get_team_responsibles(db)}
