"""Lead API endpoints."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import CompanyORM, InteractionORM, LeadORM, UserORM
from apps.api.rate_limit import (
    LEADS_BUCKET,
    LEADS_IMPORT_BUCKET,
    LEADS_IMPORT_RATE_LIMIT,
    LEADS_RATE_LIMIT,
    LEADS_WINDOW_SECONDS,
    rate_limit,
)
from apps.api.services.companies import normalize_company_name
from apps.api.services.company_service import (
    NEGOTIATION_FIELDS,
    apply_company_mirror,
    create_touch,
    link_contact_to_company,
    resolve_touch_author,
    update_company_fields,
)
from apps.api.services.task_automation import TaskAutomationService
from packages.core.models.lead import (
    ContactInfo,
    DecisionRole,
    Lead,
    LeadInteraction,
    LeadStage,
)
from packages.core.schemas.lead import (
    InteractionCreateRequest,
    LeadCreateRequest,
    LeadImportRequest,
    LeadImportResponse,
    LeadListResponse,
    LeadResponse,
    LeadStatsResponse,
    LeadUpdateRequest,
)
from packages.ml.lead_scoring import auto_tag_lead, score_lead, suggest_lead_priority

router = APIRouter(
    dependencies=[
        Depends(rate_limit(LEADS_BUCKET, LEADS_RATE_LIMIT, LEADS_WINDOW_SECONDS)),
    ]
)


def orm_to_pydantic(lead_orm: LeadORM) -> Lead:
    """Convert ORM model to Pydantic model."""
    return Lead(
        id=lead_orm.id,
        company_id=lead_orm.company_id,
        decision_role=DecisionRole(lead_orm.decision_role or DecisionRole.OTHER.value),
        name=lead_orm.name,
        source=lead_orm.source,
        stage=lead_orm.stage,
        priority=lead_orm.priority,
        score=lead_orm.score,
        contact_info=(
            ContactInfo(**lead_orm.contact_info) if lead_orm.contact_info else ContactInfo()
        ),
        tags=lead_orm.tags or [],
        product_interest=lead_orm.product_interest,
        estimated_value=lead_orm.estimated_value,
        notes=lead_orm.notes,
        owner=lead_orm.owner,
        next_action_date=lead_orm.next_action_date,
        next_message=lead_orm.next_message,
        interactions=[
            LeadInteraction(
                id=interaction.id,
                type=interaction.type,
                text=interaction.text,
                date=interaction.date,
                summary=interaction.summary,
                author=interaction.author,
                created_at=interaction.created_at,
            )
            for interaction in sorted(
                lead_orm.interactions or [],
                key=lambda item: (item.date or "", str(item.created_at or "")),
                reverse=True,
            )
        ],
        utm_source=lead_orm.utm_source,
        utm_medium=lead_orm.utm_medium,
        utm_campaign=lead_orm.utm_campaign,
        referrer_url=lead_orm.referrer_url,
        assigned_to=lead_orm.assigned_to,
        created_at=lead_orm.created_at,
        updated_at=lead_orm.updated_at,
        contacted_at=lead_orm.contacted_at,
        closed_at=lead_orm.closed_at,
    )


def add_touch_records(lead_orm: LeadORM, touches, author: str | None = None) -> None:
    """Append validated touch inputs to the lead relationship before commit."""
    today = datetime.utcnow().date().isoformat()
    for touch in touches or []:
        lead_orm.interactions.append(
            InteractionORM(
                company_id=lead_orm.company_id,
                type=touch.type.value,
                summary=(touch.summary or "").strip() or None,
                text=(touch.text or "").strip(),
                date=(touch.date or "").strip() or today,
                author=(getattr(touch, "author", None) or "").strip() or author,
                created_at=datetime.utcnow(),
            )
        )


async def resolve_valid_owner(db: AsyncSession, owner: str | None) -> str | None:
    """Validate that an owner is an active registered user."""
    if owner is None:
        return None
    cleaned = owner.strip()
    if not cleaned:
        return None
    result = await db.execute(
        select(UserORM).where(
            func.lower(UserORM.username) == cleaned.lower(),
            UserORM.is_active.is_(True),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=422,
            detail=f"Responsável não encontrado na equipe: '{owner}'.",
        )
    return user.username


@router.post("/", response_model=LeadResponse, status_code=201)
async def create_lead(
    request: LeadCreateRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Create a new lead with automatic rule-based scoring and tagging."""
    # Create initial lead for scoring
    temp_lead = Lead(
        name=request.name,
        source=request.source,
        contact_info=request.contact_info,
        tags=request.tags,
        product_interest=request.product_interest,
        estimated_value=request.estimated_value,
        notes=request.notes,
        utm_source=request.utm_source,
        utm_medium=request.utm_medium,
        utm_campaign=request.utm_campaign,
        referrer_url=request.referrer_url,
    )

    # Rule-based scoring, then tags/priority based on the final score
    score = request.score if request.score is not None else score_lead(temp_lead)
    temp_lead.score = score
    suggested_tags = auto_tag_lead(temp_lead)
    suggested_priority = suggest_lead_priority(temp_lead)

    owner = await resolve_valid_owner(db, request.owner)
    if not owner:
        session_user_id = http_request.session.get("user_id")
        if session_user_id:
            session_user = await db.get(UserORM, session_user_id)
            if session_user and session_user.is_active:
                owner = session_user.username

    # Merge user tags with AI suggested tags (preserving order)
    all_tags = list(dict.fromkeys([*request.tags, *suggested_tags]))

    lead_orm = LeadORM(
        name=request.name,
        source=request.source,
        stage=request.stage or LeadStage.NEW,
        score=score,
        priority=suggested_priority,
        decision_role=request.decision_role.value,
        contact_info=request.contact_info.model_dump(),
        tags=all_tags,
        product_interest=request.product_interest,
        estimated_value=request.estimated_value,
        notes=request.notes,
        owner=owner,
        next_action_date=request.next_action_date,
        next_message=request.next_message,
        utm_source=request.utm_source,
        utm_medium=request.utm_medium,
        utm_campaign=request.utm_campaign,
        referrer_url=request.referrer_url,
    )
    await link_contact_to_company(
        db,
        lead_orm,
        request.contact_info.company,
        defaults={
            "stage": lead_orm.stage,
            "owner": owner,
            "estimated_value": request.estimated_value,
            "next_action_date": request.next_action_date,
            "next_message": request.next_message,
            "sector": request.contact_info.sector,
            "city": request.contact_info.city,
            "site": request.contact_info.site or request.contact_info.website,
        },
    )
    touch_author = await resolve_touch_author(db, http_request, None)
    db.add(lead_orm)
    add_touch_records(lead_orm, request.touches, author=touch_author)
    await db.commit()
    result = await db.execute(select(LeadORM).where(LeadORM.id == lead_orm.id))
    lead_orm = result.scalar_one()

    lead = orm_to_pydantic(lead_orm)
    return LeadResponse(**lead.model_dump())


@router.get("/", response_model=LeadListResponse)
async def list_leads(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    stage: LeadStage | None = None,
    source: str | None = None,
    search: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """List leads with pagination and filtering."""
    query = select(LeadORM)

    # Filters
    if stage:
        query = query.where(LeadORM.stage == stage)
    if source:
        query = query.where(LeadORM.source == source)
    if search:
        query = query.where(
            (LeadORM.name.ilike(f"%{search}%"))
            | (LeadORM.contact_info["email"].as_string().ilike(f"%{search}%"))
        )

    # Count total
    count_query = select(func.count()).select_from(query.subquery())
    result = await db.execute(count_query)
    total = result.scalar_one()

    # Paginate
    query = query.order_by(LeadORM.created_at.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    leads_orm = result.scalars().all()

    leads = [LeadResponse(**orm_to_pydantic(lead).model_dump()) for lead in leads_orm]

    return LeadListResponse(
        leads=leads,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/{lead_id}", response_model=LeadResponse)
async def get_lead(
    lead_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    """Get a specific lead by ID."""
    result = await db.execute(select(LeadORM).where(LeadORM.id == lead_id))
    lead_orm = result.scalar_one_or_none()

    if not lead_orm:
        raise HTTPException(status_code=404, detail="Lead not found")

    lead = orm_to_pydantic(lead_orm)
    return LeadResponse(**lead.model_dump())


@router.patch("/{lead_id}", response_model=LeadResponse)
async def update_lead(
    lead_id: UUID,
    request: LeadUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    """Update a lead and auto-create tasks on stage transitions."""
    result = await db.execute(select(LeadORM).where(LeadORM.id == lead_id))
    lead_orm = result.scalar_one_or_none()

    if not lead_orm:
        raise HTTPException(status_code=404, detail="Lead not found")

    # Track old stage for automation
    old_stage = lead_orm.stage

    # Update fields; company-owned negotiation fields are delegated below.
    update_data = request.model_dump(exclude_unset=True)
    touches = request.touches
    update_data.pop("touches", None)
    negotiation_updates = {
        field: update_data.pop(field) for field in list(update_data) if field in NEGOTIATION_FIELDS
    }
    if "owner" in negotiation_updates:
        negotiation_updates["owner"] = await resolve_valid_owner(db, negotiation_updates["owner"])
    old_contact_info = dict(lead_orm.contact_info or {})
    old_company_text = str(old_contact_info.get("company") or "")
    contact_info_update = update_data.pop("contact_info", None)
    if contact_info_update is not None:
        merged_contact_info = {**old_contact_info, **contact_info_update}
        update_data["contact_info"] = ContactInfo(**merged_contact_info).model_dump()
    if "decision_role" in update_data and update_data["decision_role"] is not None:
        role = update_data["decision_role"]
        update_data["decision_role"] = role.value if hasattr(role, "value") else str(role)
    for field, value in update_data.items():
        if field == "contact_info":
            if value is not None:
                lead_orm.contact_info = value
        else:
            setattr(lead_orm, field, value)

    new_company_text = str((lead_orm.contact_info or {}).get("company") or "")
    company_changed = normalize_company_name(old_company_text) != normalize_company_name(
        new_company_text
    )
    current_company = await db.get(CompanyORM, lead_orm.company_id) if lead_orm.company_id else None

    if lead_orm.company_id is not None and not company_changed and current_company is not None:
        if negotiation_updates:
            await update_company_fields(db, current_company, negotiation_updates)
        else:
            apply_company_mirror(current_company, lead_orm)
    elif company_changed or lead_orm.company_id is None:
        if new_company_text.strip():
            defaults = {
                "stage": negotiation_updates.get("stage", lead_orm.stage),
                "owner": negotiation_updates.get("owner", lead_orm.owner),
                "estimated_value": negotiation_updates.get(
                    "estimated_value", lead_orm.estimated_value
                ),
                "next_action_date": negotiation_updates.get(
                    "next_action_date", lead_orm.next_action_date
                ),
                "next_message": negotiation_updates.get("next_message", lead_orm.next_message),
            }
            company = await link_contact_to_company(
                db, lead_orm, new_company_text, defaults=defaults
            )
            if company is not None and negotiation_updates:
                await update_company_fields(db, company, negotiation_updates)
            elif company is None:
                for field, value in negotiation_updates.items():
                    setattr(lead_orm, field, value)
        else:
            lead_orm.company_id = None
            for field, value in negotiation_updates.items():
                setattr(lead_orm, field, value)

    add_touch_records(lead_orm, touches)

    effective_stage = lead_orm.stage
    # Track contacted_at
    if effective_stage == LeadStage.CONTACTED and not lead_orm.contacted_at:
        lead_orm.contacted_at = datetime.utcnow()

    # Track closed_at
    if effective_stage in [LeadStage.WON, LeadStage.LOST] and not lead_orm.closed_at:
        lead_orm.closed_at = datetime.utcnow()

    lead_orm.updated_at = datetime.utcnow()

    await db.commit()

    # Auto-create tasks on stage change
    if effective_stage and effective_stage != old_stage:
        task_service = TaskAutomationService(db)
        await task_service.create_stage_transition_tasks(lead_id, effective_stage)

    result = await db.execute(select(LeadORM).where(LeadORM.id == lead_id))
    lead_orm = result.scalar_one()
    lead = orm_to_pydantic(lead_orm)
    return LeadResponse(**lead.model_dump())


@router.post("/{lead_id}/interactions", status_code=201)
async def add_interaction(
    lead_id: UUID,
    request: InteractionCreateRequest,
    http_request: Request = None,
    db: AsyncSession = Depends(get_db),
):
    """Register a new interaction for a lead (compatibility wrapper for touches)."""
    result = await db.execute(select(LeadORM).where(LeadORM.id == lead_id))
    lead_orm = result.scalar_one_or_none()
    if not lead_orm:
        raise HTTPException(status_code=404, detail="Lead not found")

    author = await resolve_touch_author(db, http_request, getattr(request, "author", None))
    try:
        interaction = await create_touch(
            db,
            company_id=lead_orm.company_id,
            contact_id=lead_orm.id,
            channel=request.type.value,
            date=request.date,
            summary=request.summary,
            text=request.text,
            author=author,
        )
        await db.commit()
        await db.refresh(interaction)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return LeadInteraction(
        id=interaction.id,
        type=interaction.type,
        text=interaction.text,
        date=interaction.date,
        summary=interaction.summary,
        author=interaction.author,
        created_at=interaction.created_at,
    )


@router.delete("/{lead_id}", status_code=204)
async def delete_lead(
    lead_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    """Delete a lead."""
    result = await db.execute(select(LeadORM).where(LeadORM.id == lead_id))
    lead_orm = result.scalar_one_or_none()

    if not lead_orm:
        raise HTTPException(status_code=404, detail="Lead not found")

    await db.delete(lead_orm)
    await db.commit()


@router.post(
    "/import",
    response_model=LeadImportResponse,
    dependencies=[
        Depends(rate_limit(LEADS_IMPORT_BUCKET, LEADS_IMPORT_RATE_LIMIT, LEADS_WINDOW_SECONDS)),
    ],
)
async def import_leads(
    request: LeadImportRequest,
    db: AsyncSession = Depends(get_db),
):
    """Bulk import leads."""
    successful = 0
    failed = 0
    errors = []

    for idx, lead_data in enumerate(request.leads):
        try:
            lead_orm = LeadORM(
                name=lead_data.name,
                source=request.source,
                stage=lead_data.stage or LeadStage.NEW,
                decision_role=lead_data.decision_role.value,
                contact_info=lead_data.contact_info.model_dump(),
                tags=lead_data.tags,
                product_interest=lead_data.product_interest,
                estimated_value=lead_data.estimated_value,
                notes=lead_data.notes,
                owner=lead_data.owner,
                next_action_date=lead_data.next_action_date,
                next_message=lead_data.next_message,
                utm_source=lead_data.utm_source,
                utm_medium=lead_data.utm_medium,
                utm_campaign=lead_data.utm_campaign,
                referrer_url=lead_data.referrer_url,
            )
            await link_contact_to_company(
                db,
                lead_orm,
                lead_data.contact_info.company,
                defaults={
                    "stage": lead_orm.stage,
                    "owner": lead_data.owner,
                    "estimated_value": lead_data.estimated_value,
                    "next_action_date": lead_data.next_action_date,
                    "next_message": lead_data.next_message,
                    "sector": lead_data.contact_info.sector,
                    "city": lead_data.contact_info.city,
                    "site": lead_data.contact_info.site or lead_data.contact_info.website,
                },
            )
            db.add(lead_orm)
            successful += 1
        except Exception as e:
            failed += 1
            errors.append(
                {
                    "index": idx,
                    "name": lead_data.name,
                    "error": str(e),
                }
            )

    await db.commit()

    return LeadImportResponse(
        total=len(request.leads),
        successful=successful,
        failed=failed,
        errors=errors,
    )


@router.get("/stats/overview", response_model=LeadStatsResponse)
async def get_lead_stats(
    db: AsyncSession = Depends(get_db),
):
    """Get lead statistics; active company values are counted once per company."""
    rows = (
        await db.execute(
            select(
                LeadORM.stage,
                LeadORM.source,
                LeadORM.priority,
                LeadORM.score,
                LeadORM.company_id,
                LeadORM.estimated_value,
                CompanyORM.stage,
                CompanyORM.estimated_value,
                CompanyORM.archived_at,
            )
            .select_from(LeadORM)
            .outerjoin(CompanyORM, LeadORM.company_id == CompanyORM.id)
        )
    ).all()
    total_leads = 0
    by_stage: dict[str, int] = {}
    by_source: dict[str, int] = {}
    by_priority: dict[str, int] = {}
    score_total = 0.0
    total_estimated_value = 0.0
    seen_companies: set = set()
    for (
        lead_stage,
        source,
        priority,
        score,
        company_id,
        lead_value,
        company_stage,
        company_value,
        archived_at,
    ) in rows:
        if company_id is not None and archived_at is not None:
            continue
        total_leads += 1
        stage = company_stage if company_id is not None and company_stage else lead_stage
        by_stage[str(stage)] = by_stage.get(str(stage), 0) + 1
        by_source[str(source)] = by_source.get(str(source), 0) + 1
        by_priority[str(priority)] = by_priority.get(str(priority), 0) + 1
        score_total += float(score or 0)
        if company_id is not None:
            if company_id not in seen_companies:
                seen_companies.add(company_id)
                total_estimated_value += float(company_value or 0)
        else:
            total_estimated_value += float(lead_value or 0)

    return LeadStatsResponse(
        total_leads=total_leads,
        by_stage=by_stage,
        by_source=by_source,
        by_priority=by_priority,
        average_score=(score_total / total_leads) if total_leads else 0.0,
        total_estimated_value=float(total_estimated_value),
    )
