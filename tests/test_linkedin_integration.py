"""Tests for the LinkedIn browser-bridge service."""

from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.api.database import Base, get_db
from apps.api.main import app
from apps.api.models import (
    CompanyORM,
    LeadORM,
    LinkedInActionORM,
    LinkedInConversationORM,
    LinkedInMessageORM,
    McpApiKeyORM,
    UserORM,
)
from apps.api.services import linkedin as service
from apps.api.services import linkedin_backfill as linkedin_backfill
from apps.api.services.linkedin import (
    LinkedInGuardError,
    LinkedInRateLimitError,
)
from apps.api.services.company_service import create_company_record
from apps.api.services.mcp_keys import generate_api_token, hash_api_token, mcp_rate_limiter
from packages.core.models.lead import LeadSource, LeadStage
from packages.core.models.linkedin import (
    LinkedInActionType,
    LinkedInMessageDirection,
    canonical_linkedin_company_url,
    canonical_linkedin_profile_url,
    is_first_degree_connection,
    normalize_connection_degree,
)
from packages.core.schemas.linkedin import (
    LinkedInActionResult,
    LinkedInActionCreateRequest,
    LinkedInCandidateInviteRequest,
    LinkedInCompanyProfileRequest,
    LinkedInConversationSync,
    LinkedInDiscoveryProfile,
    LinkedInDiscoveryRequest,
    LinkedInMessageInput,
    LinkedInProfileContactRequest,
    LinkedInSettingsUpdate,
    LinkedInSyncRequest,
)

NOW = datetime(2026, 12, 20, 12, 0, 0)
PROFILE_URL = "https://www.linkedin.com/in/ana-souza"


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _user(session, username="ana"):
    user = UserORM(
        id="11111111-1111-1111-1111-111111111111",
        username=username,
        password_hash="x",
        is_active=True,
        is_admin=False,
    )
    session.add(user)
    await session.flush()
    return user


async def _lead(session, *, url=PROFILE_URL, degree="1st", name="Ana Souza"):
    lead = LeadORM(
        name=name,
        source=LeadSource.LINKEDIN,
        stage=LeadStage.NEW,
        contact_info={"linkedin": url, "linkedin_degree": degree},
        tags=[],
    )
    session.add(lead)
    await session.flush()
    return lead


def _conversation_payload(messages, degree="1st", name="Ana Souza", url=PROFILE_URL):
    return LinkedInConversationSync(
        thread_key="thread:abc",
        thread_url="https://www.linkedin.com/messaging/thread/abc/",
        participant_name=name,
        participant_linkedin_url=url,
        connection_degree=degree,
        last_message_at=NOW,
        messages=messages,
    )


def test_degree_normalization_and_profile_canonicalization():
    assert normalize_connection_degree("1st") == "1st"
    assert normalize_connection_degree("1º grau") == "1st"
    assert normalize_connection_degree("2nd") == "2nd"
    assert normalize_connection_degree("3º grau +") == "3rd+"
    assert normalize_connection_degree("unknown") is None
    assert is_first_degree_connection("1st") is True
    assert is_first_degree_connection("2nd") is False
    assert is_first_degree_connection(None) is False
    assert (
        canonical_linkedin_profile_url("linkedin.com/in/Ana-Souza/?miniProfileUrn=abc#section")
        == "https://www.linkedin.com/in/Ana-Souza"
    )
    assert (
        canonical_linkedin_company_url("linkedin.com/company/hotel-le-canton/about/?trk=x")
        == "https://www.linkedin.com/company/hotel-le-canton"
    )


@pytest.mark.asyncio
async def test_sync_creates_lead_and_is_idempotent(db):
    user = await _user(db)
    settings = await service.get_or_create_settings(db, user.id)
    await service.update_settings(
        db, user.id, LinkedInSettingsUpdate(auto_create_leads=True, auto_qualify_on_reply=True)
    )
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="msg-1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Oi, podemos conversar?",
                        sent_at=NOW,
                    )
                ]
            )
        ]
    )
    result = await service.sync_conversations(db, user, payload)
    assert result["conversations_created"] == 1
    assert result["messages_created"] == 1
    assert result["leads_created"] == 1
    assert result["touches_created"] == 1
    await db.commit()

    lead = await _find_lead(db, PROFILE_URL)
    assert lead.source == LeadSource.LINKEDIN
    assert lead.stage == LeadStage.CONTACTED
    assert "respondeu" in lead.tags
    assert "linkedin" in lead.tags
    assert (lead.contact_info or {})["linkedin_degree"] == "1st"
    assert lead.contacted_at is not None

    messages = await _messages(db)
    assert len(messages) == 1
    assert messages[0].direction == "inbound"
    assert settings.enabled is True

    repeated = await service.sync_conversations(db, user, payload)
    assert repeated["messages_created"] == 0
    assert repeated["messages_skipped"] == 1
    assert repeated["touches_created"] == 0
    assert len(await _messages(db)) == 1
    interactions = await _touches(db)
    assert len(interactions) == 1


@pytest.mark.asyncio
async def test_sync_auto_create_baselines_history_and_keeps_latest_message_live(db):
    user = await _user(db)
    await service.update_settings(db, user.id, LinkedInSettingsUpdate(auto_create_leads=True))
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="msg-old-1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Mensagem antiga 1",
                        sent_at=NOW - timedelta(hours=2),
                    ),
                    LinkedInMessageInput(
                        external_id="msg-old-2",
                        direction=LinkedInMessageDirection.OUTBOUND,
                        sender_name="Ana",
                        text="Mensagem antiga 2",
                        sent_at=NOW - timedelta(hours=1),
                    ),
                    LinkedInMessageInput(
                        external_id="msg-latest",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Mensagem mais recente",
                        sent_at=NOW,
                    ),
                ]
            )
        ]
    )
    result = await service.sync_conversations(db, user, payload)
    assert result["leads_created"] == 1
    assert result["messages_created"] == 3
    assert result["touches_created"] == 1
    messages = sorted(await _messages(db), key=lambda item: item.sent_at)
    assert [message.is_history for message in messages] == [True, True, False]
    assert messages[-1].external_id == "msg-latest"
    assert len(await _touches(db)) == 1
    lead = await _find_lead(db, PROFILE_URL)
    assert lead.stage == LeadStage.CONTACTED
    assert "respondeu" in lead.tags


@pytest.mark.asyncio
async def test_import_conversation_baselines_existing_messages_and_new_message_updates_lead(db):
    user = await _user(db)
    initial = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="old-1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Oi",
                        sent_at=NOW - timedelta(hours=2),
                    ),
                    LinkedInMessageInput(
                        external_id="old-2",
                        direction=LinkedInMessageDirection.OUTBOUND,
                        sender_name="Ana",
                        text="Tudo bem?",
                        sent_at=NOW - timedelta(hours=1),
                    ),
                ]
            )
        ]
    )
    first = await service.sync_conversations(db, user, initial)
    assert first["leads_created"] == 0
    assert first["touches_created"] == 0
    conversation = (await _conversations(db))[0]
    lead = await service.import_conversation(db, user, conversation.id)
    assert lead.id is not None
    assert all(message.is_history for message in await _messages(db))
    assert await _touches(db) == []

    old_updated_at = NOW - timedelta(days=1)
    lead.updated_at = old_updated_at
    await db.flush()
    follow_up = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="new-1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Nova resposta",
                        sent_at=NOW + timedelta(minutes=5),
                    )
                ]
            )
        ]
    )
    result = await service.sync_conversations(db, user, follow_up)
    assert result["messages_created"] == 1
    assert result["touches_created"] == 1
    messages = await _messages(db)
    new_message = next(message for message in messages if message.external_id == "new-1")
    assert new_message.is_history is False
    old_messages = [message for message in messages if message.external_id != "new-1"]
    assert all(message.is_history for message in old_messages)
    assert len(await _touches(db)) == 1
    assert lead.stage == LeadStage.CONTACTED
    assert lead.updated_at > old_updated_at


@pytest.mark.asyncio
async def test_identical_messages_with_distinct_stable_ids_are_both_kept(db):
    user = await _user(db)
    lead = await _lead(db, degree="1st")
    await service.sync_conversations(
        db,
        user,
        LinkedInSyncRequest(conversations=[_conversation_payload([])]),
    )
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="urn:li:messagingMessage:1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Ok",
                        sent_at=NOW,
                    ),
                    LinkedInMessageInput(
                        external_id="urn:li:messagingMessage:2",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Ok",
                        sent_at=NOW + timedelta(minutes=2),
                    ),
                ]
            )
        ]
    )
    result = await service.sync_conversations(db, user, payload)
    assert result["messages_created"] == 2
    assert len(await _messages(db)) == 2
    assert len(await _touches(db)) == 2
    assert lead.stage == LeadStage.CONTACTED


@pytest.mark.asyncio
async def test_unknown_thread_key_is_stable_without_thread_or_participant_url(db):
    user = await _user(db)
    first_payload = LinkedInSyncRequest(
        conversations=[
            LinkedInConversationSync(
                participant_name="Sem Identificador",
                connection_degree=None,
                last_message_at=NOW,
                messages=[],
            )
        ]
    )
    second_payload = LinkedInSyncRequest(
        conversations=[
            LinkedInConversationSync(
                participant_name="sem identificador",
                connection_degree=None,
                last_message_at=NOW + timedelta(hours=1),
                messages=[],
            )
        ]
    )
    first = await service.sync_conversations(db, user, first_payload)
    second = await service.sync_conversations(db, user, second_payload)
    assert first["conversations_created"] == 1
    assert second["conversations_created"] == 0
    assert second["conversations_updated"] == 1
    assert len(await _conversations(db)) == 1


@pytest.mark.asyncio
async def test_list_new_leads_returns_only_accepted_connections_and_counts_status(db):
    user = await _user(db)
    accepted_tag = LeadORM(
        name="Accepted Tag",
        source=LeadSource.LINKEDIN,
        stage=LeadStage.CONTACTED,
        tags=["conexao-aceita"],
        contact_info={
            "linkedin": "https://www.linkedin.com/in/accepted-tag",
            "linkedin_degree": "1st",
            "linkedin_connected_at": "2026-12-24",
        },
    )
    invited_accepted = LeadORM(
        name="Invited Accepted",
        source=LeadSource.LINKEDIN,
        stage=LeadStage.NEW,
        tags=["convite-enviado"],
        contact_info={
            "linkedin": "https://www.linkedin.com/in/invited-accepted",
            "linkedin_degree": "1st",
        },
    )
    invited_pending = LeadORM(
        name="Invited Pending",
        source=LeadSource.LINKEDIN,
        stage=LeadStage.NEW,
        tags=["convite-enviado"],
        contact_info={
            "linkedin": "https://www.linkedin.com/in/invited-pending",
            "linkedin_degree": "2nd",
        },
    )
    regular_first = LeadORM(
        name="Regular First",
        source=LeadSource.LINKEDIN,
        stage=LeadStage.NEW,
        tags=["linkedin"],
        contact_info={
            "linkedin": "https://www.linkedin.com/in/regular-first",
            "linkedin_degree": "1st",
        },
    )
    accepted_tag.tags = ["convite-enviado", "conexao-aceita"]
    invited_accepted.contact_info = {
        "linkedin": "https://www.linkedin.com/in/invited-accepted",
        "linkedin_degree": "1st",
        "linkedin_connected_at": "2026-12-24",
    }
    legacy_accepted = LeadORM(
        name="Legacy Accepted",
        source=LeadSource.LINKEDIN,
        stage=LeadStage.CONTACTED,
        tags=["conexao-aceita"],
        contact_info={
            "linkedin": "https://www.linkedin.com/in/legacy-accepted",
            "linkedin_degree": "1st",
        },
    )
    db.add_all(
        [accepted_tag, invited_accepted, invited_pending, regular_first, legacy_accepted]
    )
    await db.flush()
    leads = await service.list_new_leads(db, user)
    assert {lead.name for lead in leads} == {"Accepted Tag", "Invited Accepted"}
    serialized = [service.serialize_new_lead(lead) for lead in leads]
    accepted_payload = next(item for item in serialized if item["name"] == "Accepted Tag")
    assert accepted_payload["stage"] == "contacted"
    assert accepted_payload["connection_degree"] == "1st"
    assert accepted_payload["connected_at"] == "2026-12-24"
    invited_payload = next(
        item for item in serialized if item["name"] == "Invited Accepted"
    )
    assert invited_payload["connected_at"] == "2026-12-24"
    status = await service.get_status(db, user)
    assert status["new_leads"] == 2


@pytest.mark.asyncio
async def test_linkedin_backfill_plan_filters_and_apply_baselines_without_touches(db):
    user = await _user(db)

    def conv(messages, **overrides):
        base = _conversation_payload(messages, **overrides)
        suffix = overrides.get("name", "default")
        return base.model_copy(
            update={
                "thread_key": f"thread:{suffix}",
                "thread_url": f"https://www.linkedin.com/messaging/thread/{suffix}/",
            }
        )

    payload = LinkedInSyncRequest(
        conversations=[
            conv(
                [
                    LinkedInMessageInput(
                        external_id="bf-1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Mensagem existente",
                        sent_at=NOW,
                    )
                ]
            ),
            conv(
                [
                    LinkedInMessageInput(
                        external_id="bf-2nd",
                        direction=LinkedInMessageDirection.INBOUND,
                        text="Oi",
                        sent_at=NOW,
                    )
                ],
                degree="2nd",
                name="Segundo Grau",
                url="https://www.linkedin.com/in/segundo-grau",
            ),
            conv(
                [
                    LinkedInMessageInput(
                        external_id="bf-unknown",
                        direction=LinkedInMessageDirection.INBOUND,
                        text="Oi",
                        sent_at=NOW,
                    )
                ],
                degree=None,
                name="Grau Desconhecido",
                url="https://www.linkedin.com/in/grau-desconhecido",
            ),
            conv(
                [
                    LinkedInMessageInput(
                        external_id="bf-no-url",
                        direction=LinkedInMessageDirection.INBOUND,
                        text="Oi",
                        sent_at=NOW,
                    )
                ],
                degree="1st",
                name="Sem URL",
                url=None,
            ),
        ]
    )
    await service.sync_conversations(db, user, payload)
    await db.commit()
    plan = await linkedin_backfill.load_linkedin_backfill_plan(db)
    assert plan["summary"] == {
        "eligible": 1,
        "create": 1,
        "link": 0,
        "skipped": 3,
        "skipped_by_reason": {
            "grau_desconhecido": 1,
            "nao_primeiro_grau": 1,
            "sem_url": 1,
        },
    }
    assert plan["eligible"][0]["participant_name"] == "Ana Souza"
    assert plan["plan_hash"]
    assert await _touches(db) == []
    report = linkedin_backfill.report_for_dry_run(plan)
    assert report["mode"] == "dry-run"
    assert report["plan_hash"] == plan["plan_hash"]

    result = await linkedin_backfill.apply_linkedin_backfill_plan(db, plan)
    assert result["leads_created"] == 1
    assert result["leads_linked"] == 0
    assert await _touches(db) == []
    lead = await _find_lead(db, PROFILE_URL)
    conversation = next(
        item for item in await _conversations(db) if item.thread_key == "thread:default"
    )
    assert conversation.lead_id == lead.id
    eligible_messages = [
        message for message in await _messages(db) if message.conversation_id == conversation.id
    ]
    assert len(eligible_messages) == 1
    assert all(message.is_history for message in eligible_messages)
    assert len([item for item in await _conversations(db) if item.lead_id]) == 1

    again = await linkedin_backfill.load_linkedin_backfill_plan(db)
    assert again["summary"]["eligible"] == 0
    second = await linkedin_backfill.apply_linkedin_backfill_plan(db, again)
    assert second["leads_created"] == 0
    assert second["leads_linked"] == 0


@pytest.mark.asyncio
async def test_linkedin_backfill_links_existing_lead_by_profile_url(db):
    user = await _user(db)
    lead = await _lead(db, url="https://www.linkedin.com/in/lead-existente", name="Lead Existente")
    conversation = LinkedInConversationORM(
        user_id=str(user.id),
        thread_key="thread:existing",
        thread_url="https://www.linkedin.com/messaging/thread/existing/",
        participant_name="Lead Existente",
        participant_linkedin_url="https://www.linkedin.com/in/lead-existente",
        connection_degree="1st",
    )
    db.add(conversation)
    await db.flush()
    plan = await linkedin_backfill.load_linkedin_backfill_plan(db)
    assert plan["summary"]["eligible"] == 1
    assert plan["summary"]["link"] == 1
    assert plan["eligible"][0]["existing_lead_id"] == str(lead.id)
    result = await linkedin_backfill.apply_linkedin_backfill_plan(db, plan)
    assert result["leads_linked"] == 1
    assert result["leads_created"] == 0
    assert conversation.lead_id == lead.id


@pytest.mark.asyncio
async def test_new_message_updates_lead_updated_at_when_stage_is_already_contacted(db):
    user = await _user(db)
    lead = await _lead(db, degree="1st")
    lead.stage = LeadStage.CONTACTED
    lead.updated_at = NOW - timedelta(days=2)
    await db.flush()
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="msg-new",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Voltando ao assunto",
                        sent_at=NOW,
                    )
                ]
            )
        ]
    )
    await service.sync_conversations(db, user, payload)
    assert lead.updated_at > NOW - timedelta(days=2)
    assert lead.stage == LeadStage.CONTACTED
    assert "respondeu" in lead.tags


@pytest.mark.asyncio
async def test_sync_cleans_presence_and_degree_from_linked_outbound_conversation(db):
    user = await _user(db)
    lead = await _lead(
        db,
        url="https://www.linkedin.com/in/edson-julkowski",
        degree="1st",
        name="Edson Julkowski",
    )
    payload = LinkedInConversationSync(
        thread_key="thread:edson",
        thread_url="https://www.linkedin.com/messaging/thread/edson/",
        participant_name=(
            "Edson Julkowski O status está disponível Dispositivo móvel • há 5 h1º grau"
        ),
        participant_linkedin_url="https://www.linkedin.com/in/edson-julkowski",
        connection_degree="1st",
        last_message_at=NOW,
        messages=[
            LinkedInMessageInput(
                external_id="outbound-edson-1",
                direction=LinkedInMessageDirection.OUTBOUND,
                sender_name="Você",
                text="Olá Edson, gostaria de me conectar à sua rede. Abraço, Adriano",
                sent_at=NOW,
            )
        ],
    )
    result = await service.sync_conversations(
        db, user, LinkedInSyncRequest(conversations=[payload])
    )
    assert result["conversations_created"] == 1
    assert result["leads_linked"] == 1
    assert result["touches_created"] == 1
    conversation = (await _conversations(db))[0]
    assert conversation.lead_id == lead.id
    assert conversation.participant_name == "Edson Julkowski"
    listed = await service.list_conversations(db, user)
    assert [item["participant_name"] for item in listed] == ["Edson Julkowski"]
    assert listed[0]["lead_id"] == str(lead.id)


@pytest.mark.asyncio
async def test_sync_cleans_unlinked_outbound_and_keeps_inbound_thread(db):
    user = await _user(db)
    outbound = LinkedInConversationSync(
        thread_key="thread:jovandro",
        thread_url="https://www.linkedin.com/messaging/thread/jovandro/",
        participant_name=(
            "Jovandro Nicolli O status está disponível Dispositivo móvel • há 16 min1º grau"
        ),
        participant_linkedin_url="https://www.linkedin.com/in/jovandro-nicolli",
        connection_degree="1st",
        last_message_at=NOW,
        messages=[
            LinkedInMessageInput(
                external_id="outbound-jovandro-1",
                direction=LinkedInMessageDirection.OUTBOUND,
                sender_name="Você",
                text="Oi Jovandro, gostaria de me conectar à sua rede. Abraço, Adriano",
                sent_at=NOW,
            )
        ],
    )
    stored = await service.sync_conversations(
        db, user, LinkedInSyncRequest(conversations=[outbound])
    )
    assert stored["conversations_created"] == 1
    assert stored["messages_created"] == 1
    conversation = (await _conversations(db))[0]
    assert conversation.participant_name == "Jovandro Nicolli"
    assert conversation.lead_id is None
    listed = await service.list_conversations(db, user)
    assert [item["participant_name"] for item in listed] == ["Jovandro Nicolli"]
    status = await service.get_status(db, user)
    assert status["conversations"] == 1

    inbound = LinkedInConversationSync(
        **{
            **outbound.model_dump(),
            "messages": [
                {
                    "external_id": "inbound-jovandro-1",
                    "direction": "inbound",
                    "sender_name": "Jovandro Nicolli",
                    "text": "Oi Adriano, tudo bem? Vamos conversar.",
                    "sent_at": NOW,
                }
            ],
        }
    )
    accepted = await service.sync_conversations(
        db, user, LinkedInSyncRequest(conversations=[inbound])
    )
    assert accepted["conversations_updated"] == 1
    assert accepted["messages_created"] == 1


@pytest.mark.asyncio
async def test_existing_unlinked_outbound_only_conversation_is_cleaned_and_visible(db):
    user = await _user(db)
    conversation = LinkedInConversationORM(
        user_id=str(user.id),
        thread_key="thread:legacy-outbound",
        thread_url="https://www.linkedin.com/messaging/thread/legacy-outbound/",
        participant_name="Legacy Invite O status está on-line Ativo agora",
        participant_linkedin_url="https://www.linkedin.com/in/legacy-invite",
        connection_degree="1st",
        created_at=NOW,
        updated_at=NOW,
        last_message_at=NOW,
    )
    db.add(conversation)
    await db.flush()
    db.add(
        LinkedInMessageORM(
            conversation_id=conversation.id,
            external_id="legacy-outbound-1",
            direction="outbound",
            sender_name="Você",
            text="Olá, gostaria de me conectar à sua rede.",
            sent_at=NOW,
            created_at=NOW,
        )
    )
    await db.flush()
    listed = await service.list_conversations(db, user)
    assert [item["participant_name"] for item in listed] == ["Legacy Invite"]
    status = await service.get_status(db, user)
    assert status["conversations"] == 1


@pytest.mark.asyncio
async def test_send_message_action_first_degree_and_pipeline_update(db):
    user = await _user(db)
    lead = await _lead(db, degree="1st")
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="msg-1",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Oi",
                        sent_at=NOW,
                    )
                ]
            )
        ]
    )
    await service.sync_conversations(db, user, payload)
    conversation = (await _conversations(db))[0]
    assert conversation.lead_id == lead.id

    action = await service.create_action(
        db,
        user,
        LinkedInActionCreateRequest(
            action_type=LinkedInActionType.MESSAGE,
            conversation_id=conversation.id,
            message="Olá Ana, tudo bem?",
            auto_approve=True,
        ),
    )
    assert action.status == "queued"
    claimed = await service.claim_action(db, user, action.id)
    assert claimed.status == "executing"
    completed = await service.complete_action(
        db,
        user,
        action.id,
        LinkedInActionResult(
            status="done",
            external_message_id="msg-2",
            sent_at=NOW,
            connection_degree="1st",
            thread_url="https://www.linkedin.com/messaging/thread/abc/",
        ),
    )
    await db.commit()
    refreshed = await db.get(LinkedInActionORM, action.id)
    assert refreshed.status == "done"
    assert completed["_stage_changes"] == []

    messages = await _messages(db)
    assert {message.direction for message in messages} == {"inbound", "outbound"}
    outbound = next(message for message in messages if message.direction == "outbound")
    assert outbound.text == "Olá Ana, tudo bem?"
    assert len(await _touches(db)) == 2

    repeated = await service.sync_conversations(
        db,
        user,
        LinkedInSyncRequest(
            conversations=[
                _conversation_payload(
                    [
                        LinkedInMessageInput(
                            external_id="dom-other-id",
                            direction=LinkedInMessageDirection.OUTBOUND,
                            sender_name="Ana",
                            text="Olá Ana, tudo bem?",
                            sent_at=NOW,
                        )
                    ]
                )
            ]
        ),
    )
    assert repeated["messages_created"] == 0
    assert len(await _messages(db)) == 2


@pytest.mark.asyncio
async def test_message_guard_blocks_unknown_or_non_network_contacts(db):
    user = await _user(db)
    lead = await _lead(db, degree="2nd")
    with pytest.raises(LinkedInGuardError):
        await service.create_action(
            db,
            user,
            LinkedInActionCreateRequest(
                action_type=LinkedInActionType.MESSAGE,
                lead_id=lead.id,
                message="Oi",
                auto_approve=True,
            ),
        )
    unknown = await _lead(db, url="https://www.linkedin.com/in/unknown", degree=None)
    with pytest.raises(LinkedInGuardError):
        await service.create_action(
            db,
            user,
            LinkedInActionCreateRequest(
                action_type=LinkedInActionType.MESSAGE,
                lead_id=unknown.id,
                message="Oi",
                auto_approve=True,
            ),
        )


@pytest.mark.asyncio
async def test_invite_rules_and_completion(db):
    user = await _user(db)
    lead = await _lead(db, degree="2nd")
    action = await service.create_action(
        db,
        user,
        LinkedInActionCreateRequest(
            action_type=LinkedInActionType.INVITE,
            lead_id=lead.id,
            note="Vamos nos conectar?",
            auto_approve=True,
        ),
    )
    assert action.status == "queued"
    await service.claim_action(db, user, action.id)
    await service.complete_action(
        db, user, action.id, LinkedInActionResult(status="done", sent_at=NOW)
    )
    await db.commit()
    refreshed_lead = await db.get(LeadORM, lead.id)
    assert refreshed_lead.stage == LeadStage.CONTACTED
    assert "convite-enviado" in refreshed_lead.tags
    assert len(await _touches(db)) == 1

    first = await _lead(db, url="https://www.linkedin.com/in/connected", degree="1st")
    with pytest.raises(LinkedInGuardError):
        await service.create_action(
            db,
            user,
            LinkedInActionCreateRequest(
                action_type=LinkedInActionType.INVITE,
                lead_id=first.id,
                auto_approve=True,
            ),
        )


@pytest.mark.asyncio
async def test_discovery_deduplicates_and_imports(db):
    user = await _user(db)
    profile = LinkedInDiscoveryProfile(
        name="Bruno Lima",
        linkedin_url="linkedin.com/in/bruno-lima/?utm=1",
        headline="CTO na Acme",
        company="Acme",
        location="São Paulo",
        connection_degree="2nd",
        source_query="CTO SaaS",
    )
    first = await service.capture_discoveries(
        db, user, LinkedInDiscoveryRequest(profiles=[profile])
    )
    assert first == {"created": 1, "updated": 0, "duplicates": 0}
    second = await service.capture_discoveries(
        db, user, LinkedInDiscoveryRequest(profiles=[profile])
    )
    assert second == {"created": 0, "updated": 1, "duplicates": 0}

    candidates = await service.list_discoveries(db, user)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.linkedin_url == "https://www.linkedin.com/in/bruno-lima"
    lead = await service.import_candidate(db, user, candidate.id)
    await db.commit()
    assert lead.source == LeadSource.LINKEDIN
    assert lead.name == "Bruno Lima"
    assert "linkedin-descoberto" in lead.tags
    assert candidate.status == "imported"
    assert candidate.lead_id == lead.id
    third = await service.capture_discoveries(
        db, user, LinkedInDiscoveryRequest(profiles=[profile])
    )
    assert third["duplicates"] == 1


@pytest.mark.asyncio
async def test_daily_limit_idempotency_and_rate_limit_spacing(db):
    user = await _user(db)
    lead = await _lead(db, degree="2nd")
    await service.update_settings(
        db, user.id, LinkedInSettingsUpdate(daily_invite_limit=1, min_interval_seconds=60)
    )
    first = await service.create_action(
        db,
        user,
        LinkedInActionCreateRequest(
            action_type=LinkedInActionType.INVITE,
            lead_id=lead.id,
            auto_approve=False,
            idempotency_key="invite-1",
        ),
    )
    assert first.status == "pending_approval"
    duplicate = await service.create_action(
        db,
        user,
        LinkedInActionCreateRequest(
            action_type=LinkedInActionType.INVITE,
            lead_id=lead.id,
            auto_approve=False,
            idempotency_key="invite-1",
        ),
    )
    assert duplicate.id == first.id
    await service.approve_action(db, user, first.id)
    await service.claim_action(db, user, first.id)
    await service.complete_action(
        db, user, first.id, LinkedInActionResult(status="done", sent_at=NOW)
    )
    second_lead = await _lead(db, url="https://www.linkedin.com/in/second", degree="2nd")
    with pytest.raises(LinkedInRateLimitError):
        await service.create_action(
            db,
            user,
            LinkedInActionCreateRequest(
                action_type=LinkedInActionType.INVITE,
                lead_id=second_lead.id,
                auto_approve=True,
            ),
        )


@pytest.mark.asyncio
async def test_verify_action_updates_degree_and_tags_network_acceptance(db):
    user = await _user(db)
    lead = await _lead(db, degree=None)
    action = await service.create_action(
        db,
        user,
        LinkedInActionCreateRequest(action_type=LinkedInActionType.VERIFY, lead_id=lead.id),
    )
    assert action.status == "queued"
    await service.claim_action(db, user, action.id)
    await service.complete_action(
        db,
        user,
        action.id,
        LinkedInActionResult(status="done", connection_degree="1º grau", sent_at=NOW),
    )
    await db.commit()
    refreshed = await db.get(LeadORM, lead.id)
    assert refreshed.contact_info["linkedin_degree"] == "1st"
    assert "conexao-aceita" in refreshed.tags
    assert refreshed.contact_info["linkedin_connected_at"]


@pytest.mark.asyncio
async def test_extension_token_scopes_and_revocation(db):
    user = await _user(db)
    token = generate_api_token()
    key = McpApiKeyORM(
        user_id=user.id,
        name="Extensão",
        token_hash=hash_api_token(token),
        token_prefix=token[:12],
        scopes="linkedin:read",
        rate_limit_per_minute=60,
    )
    db.add(key)
    await db.flush()
    mcp_rate_limiter.reset()
    resolved = await service.authenticate_extension_token(db, token, "linkedin:read")
    assert resolved.id == user.id
    with pytest.raises(service.LinkedInError) as exc:
        await service.authenticate_extension_token(db, token, "linkedin:write")
    assert exc.value.status_code == 403
    key.revoked_at = NOW
    with pytest.raises(service.LinkedInError) as revoked:
        await service.authenticate_extension_token(db, token, "linkedin:read")
    assert revoked.value.status_code == 401


@pytest.mark.asyncio
async def test_only_network_skips_messages_from_known_non_connections(db):
    user = await _user(db)
    lead = await _lead(db, degree="2nd")
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="msg-inmail",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Mensagem fora da rede",
                        sent_at=NOW,
                    )
                ],
                degree="2nd",
            )
        ]
    )
    skipped = await service.sync_conversations(db, user, payload)
    assert skipped["messages_created"] == 0
    assert skipped["messages_skipped"] == 1
    assert skipped["touches_created"] == 0
    assert await _touches(db) == []
    assert await service.list_conversations(db, user) == []

    await service.update_settings(db, user.id, LinkedInSettingsUpdate(only_network=False))
    accepted = await service.sync_conversations(db, user, payload)
    assert accepted["messages_created"] == 1
    assert accepted["touches_created"] == 1
    assert len(await service.list_conversations(db, user)) == 1
    assert lead.stage == LeadStage.CONTACTED


@pytest.mark.asyncio
async def test_http_linkedin_routes_accept_scoped_extension_token():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        user = await _user(session)
        token = generate_api_token()
        session.add(
            McpApiKeyORM(
                user_id=user.id,
                name="Extensão",
                token_hash=hash_api_token(token),
                token_prefix=token[:12],
                scopes="linkedin:read",
                rate_limit_per_minute=60,
            )
        )
        await session.commit()

    async def override_db():
        async with factory() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db
    mcp_rate_limiter.reset()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            unauthorized = await client.get("/api/v1/linkedin/status")
            assert unauthorized.status_code == 401

            headers = {"Authorization": f"Bearer {token}"}
            allowed = await client.get("/api/v1/linkedin/status", headers=headers)
            assert allowed.status_code == 200
            assert allowed.json()["settings"]["enabled"] is True

            forbidden = await client.post(
                "/api/v1/linkedin/heartbeat",
                headers=headers,
                json={"extension_version": "0.1.0"},
            )
            assert forbidden.status_code == 403
            assert "linkedin:write" in forbidden.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_sync_matches_existing_lead_with_trailing_slash_profile_url(db):
    user = await _user(db)
    lead = await _lead(db, url=f"{PROFILE_URL}/", degree="1st")
    payload = LinkedInSyncRequest(
        conversations=[
            _conversation_payload(
                [
                    LinkedInMessageInput(
                        external_id="msg-slash",
                        direction=LinkedInMessageDirection.INBOUND,
                        sender_name="Ana Souza",
                        text="Oi, tudo bem?",
                        sent_at=NOW,
                    )
                ]
            )
        ]
    )
    result = await service.sync_conversations(db, user, payload)
    assert result["leads_linked"] == 1
    assert result["leads_created"] == 0
    assert result["messages_created"] == 1
    assert result["touches_created"] == 1
    conversation = (await _conversations(db))[0]
    assert conversation.lead_id == lead.id
    assert lead.stage == LeadStage.CONTACTED


@pytest.mark.asyncio
async def test_identical_action_messages_are_both_recorded(db):
    user = await _user(db)
    await service.update_settings(db, user.id, LinkedInSettingsUpdate(min_interval_seconds=0))
    lead = await _lead(db, degree="1st")
    await service.sync_conversations(
        db,
        user,
        LinkedInSyncRequest(conversations=[_conversation_payload([])]),
    )
    conversation = (await _conversations(db))[0]
    assert conversation.lead_id == lead.id

    for _ in range(2):
        action = await service.create_action(
            db,
            user,
            LinkedInActionCreateRequest(
                action_type=LinkedInActionType.MESSAGE,
                conversation_id=conversation.id,
                message="Ok",
                auto_approve=True,
            ),
        )
        await service.claim_action(db, user, action.id)
        await service.complete_action(
            db,
            user,
            action.id,
            LinkedInActionResult(status="done", sent_at=NOW),
        )
    await db.commit()
    messages = await _messages(db)
    outbound = [message for message in messages if message.direction == "outbound"]
    assert len(outbound) == 2
    assert len(await _touches(db)) == 2


def test_candidate_invite_defaults_to_manual_approval():
    assert LinkedInCandidateInviteRequest(note="Vamos nos conectar?").auto_approve is False


@pytest.mark.asyncio
async def test_profile_contact_preview_and_apply(db):
    user = await _user(db)
    lead = await _lead(db, url=f"{PROFILE_URL}/", degree="1st")
    payload = LinkedInProfileContactRequest(
        profile_url=PROFILE_URL,
        name="Ana Souza",
        headline="Diretora de Compras",
        emails=["ana@example.com", "ANA@example.com"],
        phones=["+55 11 99999-0000"],
        websites=["https://ana.example.com"],
        address="Av. Paulista, 1000 - São Paulo",
        aniversario="27 de setembro",
        linkedin_connected_at="2026-09-19",
    )
    preview = await service.capture_profile_contact(db, user, payload)
    assert preview["matched"] is True
    assert preview["lead_id"] == str(lead.id)
    assert preview["applied"] is False
    assert preview["updated_fields"] == []
    fields = {field["field"]: field for field in preview["fields"]}
    assert set(fields) == {
        "linkedin",
        "email",
        "phone",
        "site",
        "address",
        "aniversario",
        "linkedin_connected_at",
    }
    assert fields["linkedin"]["captured"] == PROFILE_URL
    assert fields["linkedin"]["current"] == f"{PROFILE_URL}/"
    assert fields["email"]["captured"] == "ana@example.com"
    assert fields["email"]["changed"] is True
    assert fields["email"]["current"] is None
    assert "email" not in (lead.contact_info or {})

    applied = await service.capture_profile_contact(
        db, user, payload.model_copy(update={"apply": True})
    )
    assert applied["applied"] is True
    assert set(applied["updated_fields"]) == {
        "linkedin",
        "email",
        "phone",
        "site",
        "address",
        "aniversario",
        "linkedin_connected_at",
    }
    assert lead.contact_info["linkedin"] == PROFILE_URL
    assert lead.contact_info["email"] == "ana@example.com"
    assert lead.contact_info["aniversario"] == "27 de setembro"
    assert lead.contact_info["linkedin_connected_at"] == "2026-09-19"
    assert lead.contact_info["phone"] == "+55 11 99999-0000"
    assert lead.contact_info["site"] == "https://ana.example.com"
    assert lead.contact_info["address"] == "Av. Paulista, 1000 - São Paulo"

    again = await service.capture_profile_contact(
        db, user, payload.model_copy(update={"apply": True})
    )
    assert again["applied"] is True
    assert again["updated_fields"] == []
    assert all(not field["changed"] for field in again["fields"])

    missing = await service.capture_profile_contact(
        db,
        user,
        LinkedInProfileContactRequest(
            profile_url="https://www.linkedin.com/in/nao-existe",
            emails=["x@example.com"],
        ),
    )
    assert missing["matched"] is False
    assert missing["applied"] is False


@pytest.mark.asyncio
async def test_profile_contact_matches_by_name_and_fixes_corrupt_name_and_url(db):
    user = await _user(db)
    lead = await _lead(
        db,
        url="https://www.linkedin.com/in/ACoAAAmbIrEBjah8bdwhccdd9-_nucqXtObWG5I",
        degree="1st",
        name="Simone Oliveira O status está on-line Ativo agora",
    )
    payload = LinkedInProfileContactRequest(
        profile_url="https://www.linkedin.com/in/simone-oliveira76",
        name="Simone Oliveira",
    )
    preview = await service.capture_profile_contact(db, user, payload)
    assert preview["matched"] is True
    assert preview["lead_id"] == str(lead.id)
    assert preview["applied"] is False
    fields = {field["field"]: field for field in preview["fields"]}
    assert fields["name"]["current"] == "Simone Oliveira O status está on-line Ativo agora"
    assert fields["name"]["captured"] == "Simone Oliveira"
    assert fields["linkedin"]["captured"] == "https://www.linkedin.com/in/simone-oliveira76"
    assert "email" not in fields

    applied = await service.capture_profile_contact(
        db, user, payload.model_copy(update={"apply": True})
    )
    assert applied["applied"] is True
    assert set(applied["updated_fields"]) == {"name", "linkedin"}
    assert lead.name == "Simone Oliveira"
    assert (
        lead.contact_info["linkedin"]
        == "https://www.linkedin.com/in/simone-oliveira76"
    )


@pytest.mark.asyncio
async def test_company_profile_capture_updates_sector_city_site_and_linkedin(db):
    user = await _user(db)
    company = await create_company_record(db, name="Hotel Le Canton", sector="Hotelaria")
    preview = await service.capture_company_profile(
        db,
        user,
        LinkedInCompanyProfileRequest(
            company_id=company.id,
            name="Hotel Le Canton",
            linkedin="linkedin.com/company/hotel-le-canton/about/?trk=about",
            sector="Hotelaria",
            city="Rio de Janeiro",
            site="https://lecanton.com.br",
            apply=False,
        ),
    )
    assert preview["matched"] is True
    assert preview["applied"] is False
    fields = {field["field"]: field for field in preview["fields"]}
    assert fields["sector"]["changed"] is False
    assert fields["city"]["changed"] is True
    assert fields["city"]["captured"] == "Rio de Janeiro"
    assert company.city is None

    applied = await service.capture_company_profile(
        db,
        user,
        LinkedInCompanyProfileRequest(
            company_id=company.id,
            name="Hotel Le Canton",
            linkedin="linkedin.com/company/hotel-le-canton/about/?trk=about",
            sector="Hotelaria",
            city="Rio de Janeiro",
            site="https://lecanton.com.br",
            apply=True,
        ),
    )
    assert applied["applied"] is True
    assert set(applied["updated_fields"]) == {"city", "site", "linkedin"}
    assert company.sector == "Hotelaria"
    assert company.city == "Rio de Janeiro"
    assert company.site == "https://lecanton.com.br"
    assert company.linkedin == "https://www.linkedin.com/company/hotel-le-canton"
    assert applied["linkedin"] == "https://www.linkedin.com/company/hotel-le-canton"


@pytest.mark.asyncio
async def test_company_profile_capture_matches_by_name_and_returns_not_found(db):
    user = await _user(db)
    company = await create_company_record(db, name="Hotel Le Canton")
    matched = await service.capture_company_profile(
        db,
        user,
        LinkedInCompanyProfileRequest(name="Hotel Le Canton", sector="Hotelaria", apply=True),
    )
    assert matched["matched"] is True
    assert matched["company_id"] == str(company.id)
    assert company.sector == "Hotelaria"

    missing = await service.capture_company_profile(
        db,
        user,
        LinkedInCompanyProfileRequest(company_id="00000000-0000-0000-0000-000000000000", apply=True),
    )
    assert missing["matched"] is False
    assert missing["applied"] is False


@pytest.mark.asyncio
async def test_contact_capture_targets_and_only_missing_updates(db):
    user = await _user(db)
    both_missing = await _lead(db, url="https://www.linkedin.com/in/both-missing", name="Ana")
    phone_missing = await _lead(
        db, url="https://www.linkedin.com/in/phone-missing", name="Bruno"
    )
    phone_missing.contact_info = {**phone_missing.contact_info, "email": "bruno@old.com"}
    complete = await _lead(db, url="https://www.linkedin.com/in/complete", name="Carla")
    complete.contact_info = {
        **complete.contact_info,
        "email": "carla@example.com",
        "phone": "+55 11 98888-7777",
    }
    await _lead(db, url=None, name="Sem URL", degree=None)
    await db.flush()

    listing = await service.list_contact_capture_targets(db, user, limit=10)
    assert listing["total"] == 2
    assert [item["name"] for item in listing["targets"]] == ["Ana", "Bruno"]
    assert listing["targets"][0]["missing"] == ["email", "phone"]
    assert listing["targets"][1]["missing"] == ["phone"]

    result = await service.capture_profile_contact(
        db,
        user,
        LinkedInProfileContactRequest(
            profile_url="https://www.linkedin.com/in/phone-missing",
            name="Bruno",
            emails=["bruno@new.com"],
            phones=["+55 11 90000-1111"],
            apply=True,
            only_missing=True,
        ),
    )
    assert result["matched"] is True
    assert result["updated_fields"] == ["phone"]
    assert phone_missing.contact_info["email"] == "bruno@old.com"
    assert phone_missing.contact_info["phone"] == "+55 11 90000-1111"
    assert both_missing.contact_info.get("email") is None


@pytest.mark.asyncio
async def test_non_first_degree_profile_is_skipped_and_removed_from_targets(db):
    user = await _user(db)
    lead = await _lead(db, url="https://www.linkedin.com/in/second-degree", degree=None, name="Segundo Grau")
    before = await service.list_contact_capture_targets(db, user, limit=10)
    assert before["total"] == 1

    result = await service.capture_profile_contact(
        db,
        user,
        LinkedInProfileContactRequest(
            profile_url="https://www.linkedin.com/in/second-degree",
            name="Segundo Grau",
            emails=["nao-salvar@example.com"],
            phones=["+55 11 90000-0000"],
            connection_degree="2º grau",
            apply=True,
            only_missing=True,
        ),
    )
    assert result["matched"] is True
    assert result["skipped"] is True
    assert result["updated_fields"] == ["linkedin_degree"]
    assert "2º grau" in result["detail"]
    assert lead.contact_info["linkedin_degree"] == "2nd"
    assert "email" not in lead.contact_info
    assert "phone" not in lead.contact_info

    after = await service.list_contact_capture_targets(db, user, limit=10)
    assert after["total"] == 0


@pytest.mark.asyncio
async def test_profile_contact_can_target_lead_by_id_for_manual_refresh(db):
    user = await _user(db)
    lead = await _lead(db, url="https://www.linkedin.com/in/old-url", degree="1st", name="Lead Direto")
    result = await service.capture_profile_contact(
        db,
        user,
        LinkedInProfileContactRequest(
            profile_url="https://www.linkedin.com/in/novo-perfil",
            lead_id=lead.id,
            name="Lead Direto",
            emails=["direto@example.com"],
            phones=["+55 11 90000-3333"],
            aniversario="27 de setembro",
            linkedin_connected_at="2026-09-19",
            connection_degree="1st",
            apply=True,
            only_missing=False,
        ),
    )
    assert result["matched"] is True
    assert result["lead_id"] == str(lead.id)
    assert result["applied"] is True
    assert set(result["updated_fields"]) == {
        "linkedin",
        "email",
        "phone",
        "aniversario",
        "linkedin_connected_at",
    }
    assert lead.contact_info["linkedin"] == "https://www.linkedin.com/in/novo-perfil"
    assert lead.contact_info["email"] == "direto@example.com"
    assert lead.contact_info["phone"] == "+55 11 90000-3333"


@pytest.mark.asyncio
async def test_profile_contact_updates_title_company_and_relinks_company(db):
    user = await _user(db)
    lead = await _lead(db, url="https://www.linkedin.com/in/relink", degree="1st", name="Relink")
    assert lead.company_id is None
    result = await service.capture_profile_contact(
        db,
        user,
        LinkedInProfileContactRequest(
            profile_url="https://www.linkedin.com/in/relink",
            lead_id=lead.id,
            name="Relink",
            title="Diretora Comercial",
            company="Empresa Nova",
            city="São Paulo, SP",
            emails=["relink@example.com"],
            apply=True,
            only_missing=False,
        ),
    )
    assert result["matched"] is True
    assert set(result["updated_fields"]) == {"title", "company", "city", "email"}
    assert lead.contact_info["title"] == "Diretora Comercial"
    assert lead.contact_info["company"] == "Empresa Nova"
    assert lead.contact_info["city"] == "São Paulo, SP"
    assert lead.company_id is not None
    company = await db.get(CompanyORM, lead.company_id)
    assert company is not None
    assert company.name == "Empresa Nova"
    assert company.city == "São Paulo, SP"


async def _find_lead(session, url):
    from sqlalchemy import select

    result = await session.execute(select(LeadORM))
    for lead in result.scalars().all():
        if (lead.contact_info or {}).get("linkedin") == url:
            return lead
    return None


async def _messages(session):
    from sqlalchemy import select

    result = await session.execute(select(LinkedInMessageORM))
    return list(result.scalars().all())


async def _conversations(session):
    from sqlalchemy import select

    result = await session.execute(select(LinkedInConversationORM))
    return list(result.scalars().all())


async def _touches(session):
    from sqlalchemy import select

    from apps.api.models import InteractionORM

    result = await session.execute(select(InteractionORM))
    return list(result.scalars().all())
