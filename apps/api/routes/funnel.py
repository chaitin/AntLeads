"""Funnel analytics API endpoints."""

from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import CompanyORM, LeadORM
from packages.core.models.lead import LeadStage
from packages.core.schemas.funnel import FunnelResponse, FunnelStageData

router = APIRouter()


def _stage_key(stage) -> LeadStage:
    if isinstance(stage, LeadStage):
        return stage
    try:
        return LeadStage(stage)
    except ValueError:
        return LeadStage[str(stage).upper()]


@router.get("/", response_model=FunnelResponse)
async def get_funnel(
    start_date: datetime | None = Query(None),
    end_date: datetime | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Get sales funnel data; company values are counted once per company."""
    query = (
        select(
            LeadORM.stage,
            LeadORM.company_id,
            LeadORM.estimated_value,
            LeadORM.created_at,
            CompanyORM.stage,
            CompanyORM.estimated_value,
            CompanyORM.archived_at,
        )
        .select_from(LeadORM)
        .outerjoin(CompanyORM, LeadORM.company_id == CompanyORM.id)
    )
    if start_date:
        query = query.where(LeadORM.created_at >= start_date)
    if end_date:
        query = query.where(LeadORM.created_at <= end_date)
    rows = (await db.execute(query)).all()

    counts: dict[LeadStage, int] = defaultdict(int)
    values: dict[LeadStage, float] = defaultdict(float)
    seen_companies: set = set()
    for (
        lead_stage,
        company_id,
        lead_value,
        _created,
        company_stage,
        company_value,
        archived_at,
    ) in rows:
        if company_id is not None:
            if archived_at is not None:
                continue
            stage = _stage_key(company_stage or lead_stage)
            counts[stage] += 1
            if company_id not in seen_companies:
                seen_companies.add(company_id)
                values[stage] += float(company_value or 0)
        else:
            stage = _stage_key(lead_stage)
            counts[stage] += 1
            values[stage] += float(lead_value or 0)

    stage_order = [
        LeadStage.NEW,
        LeadStage.CONTACTED,
        LeadStage.QUALIFIED,
        LeadStage.PROPOSAL,
        LeadStage.WON,
        LeadStage.LOST,
    ]
    stages = []
    total_leads = sum(counts.values())
    total_value = sum(values.values())
    for idx, stage in enumerate(stage_order):
        count = counts.get(stage, 0)
        value = values.get(stage, 0.0)
        conversion_rate = None
        if idx < len(stage_order) - 1 and count > 0:
            next_count = counts.get(stage_order[idx + 1], 0)
            conversion_rate = (next_count / count) * 100 if count > 0 else 0
        stages.append(
            FunnelStageData(
                stage=stage,
                count=count,
                total_value=float(value),
                conversion_rate=conversion_rate,
                average_days=None,
            )
        )

    new_count = counts.get(LeadStage.NEW, 0)
    won_count = counts.get(LeadStage.WON, 0)
    overall_conversion = (won_count / new_count * 100) if new_count > 0 else 0
    return FunnelResponse(
        stages=stages,
        total_leads=total_leads,
        total_value=float(total_value),
        overall_conversion_rate=overall_conversion,
        period_start=start_date,
        period_end=end_date,
    )
