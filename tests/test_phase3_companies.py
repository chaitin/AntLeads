"""Tests for Phase 3 company-owned negotiation, contacts, touches and migration."""

from datetime import datetime
from uuid import UUID

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from apps.api.database import Base
from apps.api.models import CompanyORM, InteractionORM, LeadORM, UserORM
from apps.api.routes.companies import (
    add_company_contact,
    add_company_touch,
    create_company,
    get_company,
    update_company,
    update_company_contact,
)
from apps.api.routes.data import unique_export_value
from apps.api.routes.funnel import get_funnel
from apps.api.routes.leads import (
    add_interaction,
    create_lead,
    delete_lead,
    get_lead_stats,
    update_lead,
)
from apps.api.services.company_migration import (
    apply_phase3_plan,
    ensure_phase3_schema,
    load_phase3_plan,
)
from packages.core.models.lead import LeadPriority, LeadSource, LeadStage
from packages.core.schemas.company import (
    CompanyContactUpdateRequest,
    CompanyCreateRequest,
    CompanyUpdateRequest,
    TouchCreateRequest,
)
from packages.core.schemas.lead import (
    InteractionCreateRequest,
    LeadCreateRequest,
    LeadUpdateRequest,
)


def _request(session_user_id: str | None = None):
    session = {"user_id": session_user_id} if session_user_id else {}
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "session": session,
        }
    )


async def _factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_company_schema_validations():
    with pytest.raises(ValidationError):
        CompanyCreateRequest(name="X", next_message="a" * 2001)
    with pytest.raises(ValidationError):
        CompanyCreateRequest(name="X", next_action_date="31/02/2026")
    with pytest.raises(ValidationError):
        CompanyCreateRequest(name="X", next_touch_date="2026-2-1")
    with pytest.raises(ValidationError):
        CompanyContactUpdateRequest(decision_role="boss")
    with pytest.raises(ValidationError):
        TouchCreateRequest(channel="email", date="2026/12/22")
    payload = CompanyCreateRequest(
        name="X",
        next_action_date="",
        next_touch_date="2026-12-31",
        next_message="ok",
        linkedin="linkedin.com/company/acme/about/?trk=x",
    )
    assert payload.next_action_date is None
    assert payload.next_touch_date == "2026-12-31"
    assert payload.linkedin == "https://www.linkedin.com/company/acme"


@pytest.mark.asyncio
async def test_company_api_crud_contacts_touches_mirror_and_validation():
    engine, factory = await _factory()
    async with factory() as session:
        user = UserORM(username="rayol", password_hash="x", is_active=True)
        session.add(user)
        await session.commit()
        company = await create_company(
            CompanyCreateRequest(
                name=" Tirolez ",
                sector="Laticínios",
                city="São Paulo",
                site="https://tirolez.com",
                linkedin="linkedin.com/company/tirolez/",
                stage=LeadStage.CONTACTED,
                owner="RAYOL",
                estimated_value=100000,
                next_action_date="2026-12-31",
                next_message="Enviar proposta",
                next_touch_date="2026-12-23",
            ),
            db=session,
        )
        assert company["name"] == "Tirolez"
        assert company["owner"] == "rayol"
        assert company["linkedin"] == "https://www.linkedin.com/company/tirolez"
        company_id = UUID(company["id"])

        contact = await add_company_contact(
            company_id,
            __import__(
                "packages.core.schemas.company", fromlist=["CompanyContactCreateRequest"]
            ).CompanyContactCreateRequest(
                name="Marcel",
                title="Comprador",
                decision_role="decision_maker",
                email="marcel@example.com",
                linkedin="linkedin.com/in/marcel",
            ),
            db=session,
        )
        assert contact["decision_role"] == "decision_maker"
        assert contact["stage"] == "contacted"
        assert contact["owner"] == "rayol"
        assert contact["estimated_value"] == 100000
        assert contact["next_action_date"] == "2026-12-31"
        assert contact["next_message"] == "Enviar proposta"
        assert contact["contact_info"]["linkedin"] == "https://www.linkedin.com/in/marcel"

        updated_contact = await update_company_contact(
            company_id,
            UUID(contact["id"]),
            CompanyContactUpdateRequest(decision_role="influencer", title="Diretor", phone="1199"),
            db=session,
        )
        assert updated_contact["decision_role"] == "influencer"
        assert updated_contact["contact_info"]["title"] == "Diretor"

        updated = await update_company(
            company_id,
            CompanyUpdateRequest(
                stage=LeadStage.PROPOSAL,
                estimated_value=150000,
                next_message="Nova mensagem",
                next_touch_date="",
                linkedin="https://www.linkedin.com/company/tirolez-laticinios/",
                archived_at="2026-12-22T10:00:00",
            ),
            db=session,
        )
        assert updated["stage"] == "proposal"
        assert updated["linkedin"] == "https://www.linkedin.com/company/tirolez-laticinios"
        assert updated["next_touch_date"] is None
        assert updated["archived_at"].startswith("2026-12-22T10:00:00")
        lead_row = (
            await session.execute(select(LeadORM).where(LeadORM.id == UUID(contact["id"])))
        ).scalar_one()
        assert lead_row.stage == LeadStage.PROPOSAL
        assert lead_row.estimated_value == 150000
        assert lead_row.next_message == "Nova mensagem"

        touch = await add_company_touch(
            company_id,
            TouchCreateRequest(
                channel="whatsapp",
                contact_id=UUID(contact["id"]),
                date="2026-12-22",
                summary="Ligação",
                text="Cliente pediu prazo",
            ),
            _request(user.id),
            db=session,
        )
        assert touch["author"] == "rayol"
        assert touch["contact_id"] == contact["id"]
        assert touch["lead_id"] == contact["id"]
        assert touch["company_id"] == str(company_id)

        detail = await get_company(company_id, db=session)
        assert detail["company"]["next_message"] == "Nova mensagem"
        assert detail["contacts"][0]["decision_role"] == "influencer"
        assert detail["timeline"][0]["author"] == "rayol"
        assert detail["timeline"][0]["contact_name"] == "Marcel"

        with pytest.raises(HTTPException) as exc:
            await create_company(CompanyCreateRequest(name="tirolez"), db=session)
        assert exc.value.status_code == 409
    await engine.dispose()


@pytest.mark.asyncio
async def test_lead_creation_and_update_company_link_mirror_and_relink_rules():
    engine, factory = await _factory()
    async with factory() as session:
        created = await create_lead(
            LeadCreateRequest(
                name="Marcel",
                source="linkedin",
                stage=LeadStage.CONTACTED,
                estimated_value=50000,
                owner=None,
                contact_info={"company": "Tirolez", "email": "m@example.com"},
                next_message="Proposta",
                touches=[
                    {
                        "channel": "email",
                        "date": "2026-12-01",
                        "summary": "Primeiro contato",
                        "text": "Oi",
                    }
                ],
            ),
            _request(),
            db=session,
        )
        assert created.company_id is not None
        first_company_id = created.company_id

        second = await create_lead(
            LeadCreateRequest(
                name="Milene",
                source="linkedin",
                stage=LeadStage.NEW,
                contact_info={"company": "  TIROLEZ  "},
            ),
            _request(),
            db=session,
        )
        assert second.company_id == first_company_id
        assert second.stage == LeadStage.CONTACTED
        assert second.estimated_value == 50000
        assert second.next_message == "Proposta"

        partial = await update_lead(
            created.id,
            LeadUpdateRequest(contact_info={"company": "Tirolez"}),
            db=session,
        )
        assert partial.contact_info.email == "m@example.com"
        assert partial.company_id == first_company_id

        company = await session.get(CompanyORM, first_company_id)
        assert company is not None
        old_interaction = (
            await session.execute(
                select(InteractionORM).where(InteractionORM.lead_id == created.id)
            )
        ).scalar_one()
        assert old_interaction.company_id == first_company_id
        assert old_interaction.author is None

        updated = await update_lead(
            created.id,
            LeadUpdateRequest(
                stage=LeadStage.QUALIFIED,
                estimated_value=80000,
                next_message="Follow up",
            ),
            db=session,
        )
        assert updated.stage == LeadStage.QUALIFIED
        await session.refresh(company)
        assert company.stage == LeadStage.QUALIFIED
        assert company.estimated_value == 80000
        milestone = await session.get(LeadORM, second.id)
        assert milestone.stage == LeadStage.QUALIFIED
        assert milestone.estimated_value == 80000
        assert milestone.next_message == "Follow up"

        # Moving a contact to another company relinks it; historical touches keep origin company.
        moved = await update_lead(
            created.id,
            LeadUpdateRequest(
                contact_info={
                    **created.contact_info.model_dump(),
                    "company": "Lindoya Verão",
                }
            ),
            db=session,
        )
        assert moved.company_id not in (None, str(first_company_id))
        await session.refresh(old_interaction)
        assert old_interaction.company_id == first_company_id
        new_company = await session.get(CompanyORM, moved.company_id)
        assert new_company.name == "Lindoya Verão"
        new_interaction = await add_interaction(
            created.id,
            InteractionCreateRequest(type="whatsapp", text="Novo toque", date="2026-12-23"),
            _request(),
            db=session,
        )
        new_touch = (
            await session.execute(
                select(InteractionORM).where(InteractionORM.id == new_interaction.id)
            )
        ).scalar_one()
        assert new_touch.company_id == new_company.id
        assert new_touch.lead_id == created.id

        # Deleting a contact removes its own touches but keeps the company.
        await delete_lead(created.id, db=session)
        assert await session.get(LeadORM, created.id) is None
        assert await session.get(InteractionORM, old_interaction.id) is None
        assert await session.get(InteractionORM, new_touch.id) is None
        assert await session.get(CompanyORM, new_company.id) is not None
        assert await session.get(CompanyORM, first_company_id) is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_company_value_counted_once_and_archived_excluded_from_active_metrics():
    engine, factory = await _factory()
    async with factory() as session:
        company = CompanyORM(
            name="Tirolez",
            normalized_name="tirolez",
            stage=LeadStage.PROPOSAL,
            estimated_value=100000,
        )
        active = CompanyORM(
            name="Lindoya",
            normalized_name="lindoya",
            stage=LeadStage.NEW,
            archived_at=datetime(2026, 12, 1),
            estimated_value=50000,
        )
        session.add_all([company, active])
        await session.flush()
        for index in range(2):
            session.add(
                LeadORM(
                    name=f"Contact {index}",
                    source=LeadSource.LINKEDIN,
                    stage=LeadStage.PROPOSAL,
                    priority=LeadPriority.MEDIUM,
                    score=50,
                    company_id=company.id,
                    contact_info={"company": "Tirolez"},
                    tags=[],
                    estimated_value=100000,
                    created_at=datetime(2026, 12, 1, 10, index),
                    updated_at=datetime(2026, 12, 1, 10, index),
                )
            )
        session.add(
            LeadORM(
                name="Archived contact",
                source=LeadSource.LINKEDIN,
                stage=LeadStage.NEW,
                priority=LeadPriority.MEDIUM,
                score=50,
                company_id=active.id,
                contact_info={"company": "Lindoya"},
                tags=[],
                estimated_value=50000,
            )
        )
        session.add(
            LeadORM(
                name="Unlinked",
                source=LeadSource.REFERRAL,
                stage=LeadStage.NEW,
                priority=LeadPriority.MEDIUM,
                score=50,
                contact_info={},
                tags=[],
                estimated_value=7000,
            )
        )
        await session.commit()

        funnel = await get_funnel(start_date=None, end_date=None, db=session)
        assert funnel.total_value == 107000
        assert funnel.total_leads == 3
        stats = await get_lead_stats(db=session)
        assert stats.total_leads == 3
        assert stats.total_estimated_value == 107000

        records = [
            {"id": str(lead.id)} for lead in (await session.execute(select(LeadORM))).scalars()
        ]
        assert await unique_export_value(session, records) == 107000
    await engine.dispose()


@pytest.mark.asyncio
async def test_phase3_migration_rebuilds_interactions_backfills_and_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE leads (id CHAR(32) PRIMARY KEY, name TEXT, contact_info JSON, "
                "stage TEXT, owner TEXT, estimated_value FLOAT, next_action_date TEXT, "
                "next_message TEXT, created_at DATETIME, updated_at DATETIME)"
            )
        )
        await conn.execute(
            text(
                "CREATE TABLE companies (id CHAR(32) PRIMARY KEY, name TEXT, normalized_name TEXT, created_at DATETIME, updated_at DATETIME)"
            )
        )
        await conn.execute(
            text(
                "CREATE TABLE lead_interactions (id CHAR(32) PRIMARY KEY, lead_id CHAR(32) NOT NULL, "
                "type TEXT, summary TEXT, text TEXT, date TEXT, created_at DATETIME, "
                "FOREIGN KEY(lead_id) REFERENCES leads(id) ON DELETE CASCADE)"
            )
        )
        await conn.execute(
            text("CREATE INDEX ix_lead_interactions_lead_id ON lead_interactions(lead_id)")
        )
        company_id = "a" * 32
        marcel_id = "a1" * 16
        milene_id = "b2" * 16
        sem_id = "c3" * 16
        touch_id = "d4" * 16
        await conn.execute(
            text(
                "INSERT INTO companies (id, name, normalized_name, created_at, updated_at) "
                "VALUES (:id, 'Tirolez', 'tirolez', '2026-12-01', '2026-12-01')"
            ),
            {"id": company_id},
        )
        for lead_id, name, company, stage, value, msg in [
            (marcel_id, "Marcel", "Tirolez", "CONTACTED", 50000, "Proposta"),
            (milene_id, "Milene", "Tirolez", "PROPOSAL", 60000, "Outra"),
            (sem_id, "Sem Empresa", None, "NEW", 1000, None),
        ]:
            info = '{"company":"Tirolez"}' if company else "{}"
            await conn.execute(
                text(
                    "INSERT INTO leads (id, name, contact_info, stage, owner, estimated_value, next_action_date, next_message, created_at, updated_at) "
                    "VALUES (:id, :name, :info, :stage, 'rayol', :value, '2026-12-31', :msg, '2026-12-01', '2026-12-01')"
                ),
                {
                    "id": lead_id,
                    "name": name,
                    "info": info,
                    "stage": stage,
                    "value": value,
                    "msg": msg,
                },
            )
        await conn.execute(
            text(
                "INSERT INTO lead_interactions (id, lead_id, type, summary, text, date, created_at) "
                "VALUES (:id, :lead, 'email', 'Oi', 'Texto', '2026-12-01', '2026-12-01')"
            ),
            {"id": touch_id, "lead": marcel_id},
        )
        (
            await conn.execute(
                text("UPDATE leads SET company_id = :company WHERE id IN (:a, :b)"),
                {"company": company_id, "a": marcel_id, "b": milene_id},
            )
            if False
            else None
        )

    # Add the Phase 2 column in legacy schema before running Phase 3.
    async with engine.begin() as conn:
        cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(leads)"))).fetchall()}
        if "company_id" not in cols:
            await conn.execute(text("ALTER TABLE leads ADD COLUMN company_id CHAR(32)"))
        await conn.execute(
            text("UPDATE leads SET company_id = :company WHERE id IN (:a, :b)"),
            {"company": "a" * 32, "a": "a1" * 16, "b": "b2" * 16},
        )

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        dry = await load_phase3_plan(session)
        assert len(dry["companies"]) == 1
        assert len(dry["companies"][0]["contacts"]) == 2
        assert dry["divergences"]  # divergent stage/value/message in Tirolez
        assert dry["touches"]["to_backfill_company_id"] == 1
        assert len(dry["leads_without_company"]) == 1
        dry_hash = dry["plan_hash"]

    await ensure_phase3_schema(engine)
    async with factory() as session:
        cols = {
            row[1]
            for row in (
                await session.execute(text("PRAGMA table_info(lead_interactions)"))
            ).fetchall()
        }
        info = {
            row[1]: row
            for row in (
                await session.execute(text("PRAGMA table_info(lead_interactions)"))
            ).fetchall()
        }
        assert {"company_id", "author"} <= cols
        assert info["lead_id"][3] == 0  # nullable
        tables = {
            row[0]
            for row in (
                await session.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
            ).fetchall()
        }
        assert "lead_interactions_backup_p3" in tables
        count = (await session.execute(text("SELECT COUNT(*) FROM lead_interactions"))).scalar_one()
        assert count == 1
        current = await load_phase3_plan(session)
        assert current["plan_hash"] == dry_hash

    async with factory() as session:
        plan = await load_phase3_plan(session)
        report = await apply_phase3_plan(session, plan)
        assert report["contacts_synced"] == 2
        assert report["touches_backfilled"] == 1
        company = (await session.execute(select(CompanyORM))).scalar_one()
        assert company.stage == LeadStage.PROPOSAL  # highest non-lost
        assert company.estimated_value == 60000
        assert company.next_message == "Outra"
        contacts = (
            await session.execute(
                text(
                    "SELECT stage, estimated_value, next_message FROM leads "
                    "WHERE company_id = :company"
                ),
                {"company": "a" * 32},
            )
        ).fetchall()
        assert len(contacts) == 2
        assert all(row[0] == "PROPOSAL" for row in contacts)
        assert all(row[1] == 60000 for row in contacts)
        unlinked = (
            await session.execute(
                text("SELECT estimated_value FROM leads WHERE company_id IS NULL")
            )
        ).scalar_one()
        assert unlinked == 1000
        touch = (
            await session.execute(text("SELECT id, company_id, author FROM lead_interactions"))
        ).fetchone()
        assert str(touch[0]).replace("-", "") == "d4" * 16
        assert str(touch[1]).replace("-", "") == "a" * 32
        assert touch[2] is None

        second = await load_phase3_plan(session)
        assert second["divergences"] == []
        assert second["touches"]["to_backfill_company_id"] == 0
        await apply_phase3_plan(session, second)
        company_count = (await session.execute(select(func.count(CompanyORM.id)))).scalar_one()
        assert company_count == 1
    await engine.dispose()


def test_interaction_create_accepts_service_author_field():
    payload = InteractionCreateRequest(type="email", text="Oi", author="rayol")
    assert payload.author == "rayol"
