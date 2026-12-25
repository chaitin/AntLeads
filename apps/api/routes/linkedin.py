"""LinkedIn browser-bridge endpoints.

Authentication accepts either a logged-in uPlay Leads session (dashboard) or an individual
`adk_...` API key created with the `linkedin:read`/`linkedin:write` scopes (extension).
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import get_db
from apps.api.models import LeadORM, UserORM
from apps.api.rate_limit import (
    LINKEDIN_BUCKET,
    LINKEDIN_RATE_LIMIT,
    LINKEDIN_WINDOW_SECONDS,
    rate_limit,
)
from apps.api.services import linkedin as linkedin_service
from apps.api.services.linkedin import LinkedInError
from packages.core.schemas.linkedin import (
    LinkedInActionResult,
    LinkedInActionCreateRequest,
    LinkedInCandidateInviteRequest,
    LinkedInCompanyProfileRequest,
    LinkedInCompanyProfileResponse,
    LinkedInConversationResponse,
    LinkedInDiscoveryRequest,
    LinkedInDiscoveryResponse,
    LinkedInHeartbeatRequest,
    LinkedInProfileContactRequest,
    LinkedInProfileContactResponse,
    LinkedInSettingsUpdate,
    LinkedInSyncRequest,
    LinkedInSyncResponse,
)

logger = logging.getLogger("antleads.linkedin")

router = APIRouter(
    dependencies=[
        Depends(rate_limit(LINKEDIN_BUCKET, LINKEDIN_RATE_LIMIT, LINKEDIN_WINDOW_SECONDS))
    ]
)


async def _resolve_actor(request: Request, db: AsyncSession, scope: str) -> UserORM:
    session_user_id = request.session.get("user_id") if request else None
    if session_user_id:
        user = await db.get(UserORM, session_user_id)
        if user is not None and user.is_active:
            return user
        raise HTTPException(status_code=401, detail="Not authenticated")
    header = request.headers.get("authorization", "") if request else ""
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    return await linkedin_service.authenticate_extension_token(db, token, scope)


async def get_linkedin_reader(request: Request, db: AsyncSession = Depends(get_db)) -> UserORM:
    return await _resolve_actor(request, db, "linkedin:read")


async def get_linkedin_writer(request: Request, db: AsyncSession = Depends(get_db)) -> UserORM:
    return await _resolve_actor(request, db, "linkedin:write")


@router.get("/status")
async def get_status(
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    return await linkedin_service.get_status(db, user)


@router.get("/settings")
async def get_settings(
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    settings = await linkedin_service.get_or_create_settings(db, user.id)
    return linkedin_service.serialize_settings(settings)


@router.patch("/settings")
async def patch_settings(
    payload: LinkedInSettingsUpdate,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    settings = await linkedin_service.update_settings(db, user.id, payload)
    await db.commit()
    return linkedin_service.serialize_settings(settings)


@router.post("/heartbeat")
async def heartbeat(
    payload: LinkedInHeartbeatRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    result = await linkedin_service.heartbeat(db, user, payload)
    await db.commit()
    return result


@router.post("/sync/conversations", response_model=LinkedInSyncResponse)
async def sync_conversations(
    payload: LinkedInSyncRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    result = await linkedin_service.sync_conversations(db, user, payload)
    stage_changes = result.pop("_stage_changes", [])
    await db.commit()
    await linkedin_service.trigger_stage_tasks(db, stage_changes)
    logger.info(
        "linkedin sync [%s]: input_conversations=%d input_messages=%d created_conversations=%d "
        "updated_conversations=%d created_messages=%d skipped_messages=%d",
        payload.client_sync_id or "-",
        len(payload.conversations),
        sum(len(conversation.messages) for conversation in payload.conversations),
        result.get("conversations_created", 0),
        result.get("conversations_updated", 0),
        result.get("messages_created", 0),
        result.get("messages_skipped", 0),
    )
    return LinkedInSyncResponse(**result)


@router.get("/conversations")
async def list_conversations(
    limit: int = Query(100, ge=1, le=500),
    only_network: bool | None = Query(None),
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    conversations = await linkedin_service.list_conversations(
        db, user, limit=limit, only_network=only_network
    )
    return {"conversations": conversations}


@router.get("/conversations/{conversation_id}", response_model=LinkedInConversationResponse)
async def get_conversation(
    conversation_id: UUID,
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    conversation = await linkedin_service.get_conversation(db, user, conversation_id)
    lead = await db.get(LeadORM, conversation.lead_id) if conversation.lead_id else None
    return linkedin_service.serialize_conversation(conversation, lead=lead, include_messages=True)


@router.post("/conversations/{conversation_id}/import", status_code=201)
async def import_conversation(
    conversation_id: UUID,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    lead = await linkedin_service.import_conversation(db, user, conversation_id)
    await db.commit()
    return {"lead_id": str(lead.id), "name": lead.name}


@router.get("/actions")
async def list_actions(
    status: str | None = Query(None),
    action_type: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    actions = await linkedin_service.list_actions(
        db, user, status=status, action_type=action_type, limit=limit
    )
    return {
        "actions": [linkedin_service.serialize_action(action) for action in actions],
        "server_time": linkedin_service._utcnow().isoformat(),
    }


@router.post("/actions", status_code=201)
async def create_action(
    payload: LinkedInActionCreateRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    action = await linkedin_service.create_action(db, user, payload)
    await db.commit()
    return linkedin_service.serialize_action(action)


@router.post("/actions/{action_id}/approve")
async def approve_action(
    action_id: UUID,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    action = await linkedin_service.approve_action(db, user, action_id)
    await db.commit()
    return linkedin_service.serialize_action(action)


@router.post("/actions/{action_id}/cancel")
async def cancel_action(
    action_id: UUID,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    action = await linkedin_service.cancel_action(db, user, action_id)
    await db.commit()
    return linkedin_service.serialize_action(action)


@router.post("/actions/{action_id}/claim")
async def claim_action(
    action_id: UUID,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    action = await linkedin_service.claim_action(db, user, action_id)
    await db.commit()
    return linkedin_service.serialize_action(action)


@router.post("/actions/{action_id}/complete")
async def complete_action(
    action_id: UUID,
    payload: LinkedInActionResult,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    result = await linkedin_service.complete_action(db, user, action_id, payload)
    stage_changes = result.pop("_stage_changes", [])
    action = result["action"]
    await db.commit()
    await linkedin_service.trigger_stage_tasks(db, stage_changes)
    return linkedin_service.serialize_action(action)


@router.get("/new-leads")
async def list_new_leads(
    limit: int = Query(100, ge=1, le=200),
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    leads = await linkedin_service.list_new_leads(db, user, limit=limit)
    return {
        "leads": [linkedin_service.serialize_new_lead(lead) for lead in leads],
        "total": len(leads),
    }


@router.get("/discoveries")
async def list_discoveries(
    status: str | None = Query("new"),
    limit: int = Query(100, ge=1, le=200),
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    discovery_status = None if status in {"all", ""} else status
    discoveries = await linkedin_service.list_discoveries(
        db, user, status=discovery_status, limit=limit
    )
    return {
        "discoveries": [
            linkedin_service.serialize_candidate(candidate) for candidate in discoveries
        ]
    }


@router.post("/discoveries", response_model=LinkedInDiscoveryResponse)
async def capture_discoveries(
    payload: LinkedInDiscoveryRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    stats = await linkedin_service.capture_discoveries(db, user, payload)
    await db.commit()
    return LinkedInDiscoveryResponse(**stats)


@router.post("/discoveries/{candidate_id}/import", status_code=201)
async def import_discovery(
    candidate_id: UUID,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    lead = await linkedin_service.import_candidate(db, user, candidate_id)
    await db.commit()
    return {"lead_id": str(lead.id), "name": lead.name}


@router.post("/discoveries/{candidate_id}/dismiss")
async def dismiss_discovery(
    candidate_id: UUID,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    candidate = await linkedin_service.dismiss_candidate(db, user, candidate_id)
    await db.commit()
    return linkedin_service.serialize_candidate(candidate)


@router.get("/profile/contact/targets")
async def list_profile_contact_targets(
    limit: int = Query(25, ge=1, le=100),
    user: UserORM = Depends(get_linkedin_reader),
    db: AsyncSession = Depends(get_db),
):
    """List leads with a LinkedIn URL that are missing email and/or phone."""
    return await linkedin_service.list_contact_capture_targets(db, user, limit=limit)


@router.post("/company/profile", response_model=LinkedInCompanyProfileResponse)
async def capture_company_profile(
    payload: LinkedInCompanyProfileRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    """Preview or apply company details captured from a LinkedIn company page."""
    result = await linkedin_service.capture_company_profile(db, user, payload)
    if payload.apply and result.get("applied"):
        await db.commit()
    return result


@router.post("/profile/contact", response_model=LinkedInProfileContactResponse)
async def capture_profile_contact(
    payload: LinkedInProfileContactRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    """Preview or apply contact details captured from a LinkedIn profile modal."""
    result = await linkedin_service.capture_profile_contact(db, user, payload)
    if payload.apply and result.get("applied"):
        await db.commit()
    return result


@router.post("/discoveries/{candidate_id}/invite", status_code=201)
async def invite_discovery(
    candidate_id: UUID,
    payload: LinkedInCandidateInviteRequest,
    user: UserORM = Depends(get_linkedin_writer),
    db: AsyncSession = Depends(get_db),
):
    action, lead = await linkedin_service.invite_candidate(
        db, user, candidate_id, payload.note, payload.auto_approve
    )
    await db.commit()
    return {
        "action": linkedin_service.serialize_action(action),
        "lead_id": str(lead.id),
    }


__all__ = ["router", "LinkedInError"]
