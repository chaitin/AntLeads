"""Company, contact and touch endpoints (Phase 3 company-owned funnel)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from apps.api.database import get_db
from apps.api.models import CompanyORM, InteractionORM, LeadORM
from apps.api.rate_limit import (
    COMPANIES_BUCKET,
    COMPANIES_RATE_LIMIT,
    COMPANIES_WINDOW_SECONDS,
    rate_limit,
)
from apps.api.routes.leads import orm_to_pydantic
from apps.api.services.company_service import (
    CompanyExistsError,
    create_company_record,
    create_contact_for_company,
    create_touch,
    resolve_touch_author,
    update_company_fields,
    update_contact_fields,
)
from packages.core.schemas.company import (
    CompanyContactCreateRequest,
    CompanyContactUpdateRequest,
    CompanyCreateRequest,
    CompanyUpdateRequest,
    TouchCreateRequest,
)
from packages.core.schemas.lead import LeadResponse, validate_iso_date

router = APIRouter(
    dependencies=[
        Depends(rate_limit(COMPANIES_BUCKET, COMPANIES_RATE_LIMIT, COMPANIES_WINDOW_SECONDS))
    ]
)


def _company_summary(company: CompanyORM) -> dict:
    return {
        "id": str(company.id),
        "name": company.name,
        "normalized_name": company.normalized_name,
        "sector": company.sector,
        "city": company.city,
        "site": company.site,
        "linkedin": company.linkedin,
        "stage": company.stage.value if hasattr(company.stage, "value") else str(company.stage),
        "owner": company.owner,
        "estimated_value": company.estimated_value,
        "next_action_date": validate_iso_date(company.next_action_date, "next_action_date"),
        "next_message": company.next_message,
        "next_touch_date": validate_iso_date(company.next_touch_date, "next_touch_date"),
        "archived_at": company.archived_at.isoformat() if company.archived_at else None,
        "created_at": company.created_at.isoformat() if company.created_at else None,
        "updated_at": company.updated_at.isoformat() if company.updated_at else None,
    }


def _touch_dict(touch: InteractionORM, contact_name: str | None = None) -> dict:
    return {
        "id": str(touch.id),
        "company_id": str(touch.company_id) if touch.company_id else None,
        "contact_id": str(touch.lead_id) if touch.lead_id else None,
        "lead_id": str(touch.lead_id) if touch.lead_id else None,
        "contact_name": contact_name or "",
        "type": touch.type,
        "channel": touch.type,
        "date": touch.date,
        "summary": touch.summary or "",
        "text": touch.text or "",
        "author": touch.author,
        "created_at": touch.created_at.isoformat() if touch.created_at else None,
    }


@router.get("")
async def list_companies(db: AsyncSession = Depends(get_db)):
    """List persisted companies with contact and touch counts."""
    result = await db.execute(
        select(CompanyORM)
        .options(selectinload(CompanyORM.leads).selectinload(LeadORM.interactions))
        .order_by(CompanyORM.name)
    )
    companies = result.scalars().all()
    company_only_counts = dict(
        (
            await db.execute(
                select(InteractionORM.company_id, func.count(InteractionORM.id))
                .where(
                    InteractionORM.company_id.isnot(None),
                    InteractionORM.lead_id.is_(None),
                )
                .group_by(InteractionORM.company_id)
            )
        ).all()
    )
    return {
        "companies": [
            {
                **_company_summary(company),
                "contact_count": len(company.leads or []),
                "touch_count": sum(len(lead.interactions or []) for lead in (company.leads or []))
                + int(company_only_counts.get(company.id, 0)),
            }
            for company in companies
        ]
    }


@router.get("/{company_id}")
async def get_company(company_id: UUID, db: AsyncSession = Depends(get_db)):
    """Return a company with its contacts and consolidated touch timeline."""
    result = await db.execute(
        select(CompanyORM)
        .options(selectinload(CompanyORM.leads).selectinload(LeadORM.interactions))
        .where(CompanyORM.id == company_id)
    )
    company = result.scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")

    contacts = sorted(company.leads or [], key=lambda lead: (lead.name or "").casefold())
    contact_names = {lead.id: lead.name for lead in contacts}
    touches_by_id: dict[UUID, InteractionORM] = {}
    for lead in contacts:
        for interaction in lead.interactions or []:
            touches_by_id[interaction.id] = interaction
    result = await db.execute(select(InteractionORM).where(InteractionORM.company_id == company.id))
    for interaction in result.scalars().all():
        touches_by_id[interaction.id] = interaction

    timeline = [
        _touch_dict(touch, contact_names.get(touch.lead_id)) for touch in touches_by_id.values()
    ]
    timeline.sort(
        key=lambda item: (item["date"] or "", item["created_at"] or ""),
        reverse=True,
    )

    return {
        "company": _company_summary(company),
        "contacts": [
            LeadResponse(**orm_to_pydantic(lead).model_dump()).model_dump(mode="json")
            for lead in contacts
        ],
        "timeline": timeline,
    }


@router.post("", status_code=201)
async def create_company(
    payload: CompanyCreateRequest,
    db: AsyncSession = Depends(get_db),
):
    """Create a company."""
    try:
        company = await create_company_record(
            db,
            name=payload.name,
            sector=payload.sector,
            city=payload.city,
            site=payload.site,
            linkedin=payload.linkedin,
            stage=payload.stage,
            owner=payload.owner,
            estimated_value=payload.estimated_value,
            next_action_date=payload.next_action_date,
            next_message=payload.next_message,
            next_touch_date=payload.next_touch_date,
            archived_at=payload.archived_at,
        )
        await db.commit()
        await db.refresh(company)
    except CompanyExistsError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _company_summary(company)


@router.patch("/{company_id}")
async def update_company(
    company_id: UUID,
    payload: CompanyUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    """Update company ownership/negotiation fields and mirror linked contacts."""
    company = await db.get(CompanyORM, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    updates = payload.model_dump(exclude_unset=True)
    try:
        await update_company_fields(db, company, updates)
        await db.commit()
        await db.refresh(company)
    except CompanyExistsError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _company_summary(company)


@router.post("/{company_id}/contacts", status_code=201)
async def add_company_contact(
    company_id: UUID,
    payload: CompanyContactCreateRequest,
    db: AsyncSession = Depends(get_db),
):
    """Add a contact to a company."""
    company = await db.get(CompanyORM, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    try:
        lead = await create_contact_for_company(db, company, payload)
        await db.commit()
        await db.refresh(lead)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return LeadResponse(**orm_to_pydantic(lead).model_dump()).model_dump(mode="json")


@router.patch("/{company_id}/contacts/{contact_id}")
async def update_company_contact(
    company_id: UUID,
    contact_id: UUID,
    payload: CompanyContactUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    """Update contact fields and decision role inside a company."""
    lead = await db.get(LeadORM, contact_id)
    if not lead or lead.company_id != company_id:
        raise HTTPException(status_code=404, detail="Contact not found in this company")
    updates = payload.model_dump(exclude_unset=True)
    try:
        await update_contact_fields(db, lead, updates)
        await db.commit()
        await db.refresh(lead)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return LeadResponse(**orm_to_pydantic(lead).model_dump()).model_dump(mode="json")


@router.post("/{company_id}/touches", status_code=201)
async def add_company_touch(
    company_id: UUID,
    payload: TouchCreateRequest,
    http_request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Register a touch in a company timeline, optionally linked to a contact."""
    company = await db.get(CompanyORM, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    author = await resolve_touch_author(db, http_request, payload.author)
    try:
        touch = await create_touch(
            db,
            company_id=company.id,
            contact_id=payload.contact_id,
            channel=payload.channel.value,
            date=payload.date,
            summary=payload.summary,
            text=payload.text,
            author=author,
        )
        await db.commit()
        await db.refresh(touch)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    contact = await db.get(LeadORM, touch.lead_id) if touch.lead_id else None
    return _touch_dict(touch, contact.name if contact else None)
