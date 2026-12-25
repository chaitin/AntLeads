"""Tests for Phase 2 company grouping, migration, schema and read API."""

from datetime import datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.api.database import Base
from apps.api.models import CompanyORM, InteractionORM, LeadORM
from apps.api.routes.companies import get_company, list_companies
from apps.api.services.companies import (
    build_company_migration_plan,
    ensure_company_schema,
    normalize_company_name,
    run_company_migration,
)
from packages.core.models.lead import LeadPriority, LeadSource, LeadStage


def _lead(id, name=None, company="", stage=LeadStage.NEW, touches=0, company_id=None):
    return {
        "id": id,
        "name": name or id,
        "company": company,
        "company_id": company_id,
        "touches": touches,
        "created_at": "2026-12-01T10:00:00",
        "stage": stage,
    }


def _plan_inputs():
    leads = [
        _lead("m", "Marcel de Barros", "Tirolez", LeadStage.CONTACTED, touches=1),
        _lead("mi", "Milene Castilho", "Tirolez", LeadStage.PROPOSAL, touches=2),
        _lead("r", "Renata Ibiapim", "Tirolez", LeadStage.QUALIFIED),
        _lead("e", "Everson", "Tirolez", LeadStage.LOST),
        _lead("c", "Cesar Dib", "Lindoya Verão", LeadStage.CONTACTED, touches=1),
        _lead("ltda", "Contato Ltda", "Tirolez Ltda", LeadStage.NEW),
        _lead("none", "Sem Empresa", "", LeadStage.NEW),
    ]
    return leads, []


def test_normalize_company_name_matches_frontend_rules():
    assert normalize_company_name("  Lindoya   Verão  ") == "lindoya verao"
    assert normalize_company_name("TIROLEZ") == "tirolez"
    assert normalize_company_name("Tirolez Ltda") == "tirolez ltda"
    assert normalize_company_name("Tirolez") != normalize_company_name("Tirolez Ltda")
    assert normalize_company_name("") == ""
    assert normalize_company_name(None) == ""


def test_plan_tirolez_lindoya_no_company_and_ambiguity():
    leads, existing = _plan_inputs()
    # add stage for apply-like report? pure plan ignores stage
    plan = build_company_migration_plan(leads, existing)
    companies = {item["normalized_name"]: item for item in plan["companies"]}
    assert set(companies) == {"tirolez", "lindoya verao", "tirolez ltda"}
    tirolez = companies["tirolez"]
    assert tirolez["name"] == "Tirolez"
    assert tirolez["contacts"] == 4
    assert tirolez["contact_names"] == [
        "Marcel de Barros",
        "Milene Castilho",
        "Renata Ibiapim",
        "Everson",
    ]
    assert tirolez["touches"] == 3
    lindoya = companies["lindoya verao"]
    assert lindoya["contacts"] == 1
    assert lindoya["contact_names"] == ["Cesar Dib"]
    assert lindoya["touches"] == 1
    assert plan["leads_without_company"] == [{"id": "none", "name": "Sem Empresa"}]
    assert plan["leads_to_link"] == 6  # 4 Tirolez + 1 Lindoya + 1 Tirolez Ltda

    assert len(plan["ambiguous_groups"]) == 1
    assert companies["tirolez"]["needs_review"] is True
    assert companies["tirolez ltda"]["needs_review"] is True
    assert companies["lindoya verao"]["needs_review"] is False


def test_plan_name_frequency_tie_and_existing_company_reuse():
    leads = [
        _lead("1", "A", "Empresa Alfa"),
        _lead("2", "B", "Empresa Alfa"),
        _lead("3", "C", "Empresa Alfa Ltda"),
        _lead("4", "D", "Empresa Alfa Ltda"),
    ]
    existing = [
        {"id": "abc-123", "name": "Empresa Alfa", "normalized_name": "empresa alfa"},
    ]
    plan = build_company_migration_plan(leads, existing)
    by_key = {item["normalized_name"]: item for item in plan["companies"]}
    assert by_key["empresa alfa"]["existing"] is True
    assert by_key["empresa alfa"]["id"] == "abc123"
    assert by_key["empresa alfa"]["contacts"] == 2
    assert by_key["empresa alfa ltda"]["existing"] is False
    assert by_key["empresa alfa ltda"]["contacts"] == 2
    # Tie between two names each appearing 2 times picks the first encountered variant.
    assert by_key["empresa alfa ltda"]["name"] == "Empresa Alfa Ltda"


@pytest.mark.asyncio
async def test_schema_migration_creates_companies_and_adds_company_id():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE leads (id CHAR(32) PRIMARY KEY, name VARCHAR(200))"))
    await ensure_company_schema(engine)
    async with engine.begin() as conn:
        lead_columns = {
            row[1] for row in (await conn.execute(text("PRAGMA table_info(leads)"))).fetchall()
        }
        tables = {
            row[0]
            for row in (
                await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
            ).fetchall()
        }
    assert "company_id" in lead_columns
    assert "companies" in tables
    await engine.dispose()


@pytest.mark.asyncio
async def test_schema_migration_adds_linkedin_column_to_existing_companies_table():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE companies (id CHAR(32) PRIMARY KEY, name TEXT, "
                "normalized_name TEXT, created_at DATETIME, updated_at DATETIME)"
            )
        )
    await ensure_company_schema(engine)
    async with engine.begin() as conn:
        company_columns = {
            row[1]
            for row in (await conn.execute(text("PRAGMA table_info(companies)"))).fetchall()
        }
    assert "linkedin" in company_columns
    await engine.dispose()


@pytest.mark.asyncio
async def test_dry_run_does_not_write_and_apply_is_idempotent():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        leads = []
        for index, (name, company, stage, touches) in enumerate(
            [
                ("Marcel de Barros", "Tirolez", LeadStage.CONTACTED, 1),
                ("Milene Castilho", "Tirolez", LeadStage.PROPOSAL, 2),
                ("Renata Ibiapim", "Tirolez", LeadStage.QUALIFIED, 0),
                ("Everson", "Tirolez", LeadStage.LOST, 0),
                ("Cesar Dib", "Lindoya Verão", LeadStage.CONTACTED, 1),
                ("Sem Empresa", "", LeadStage.NEW, 0),
            ]
        ):
            lead = LeadORM(
                name=name,
                source=LeadSource.LINKEDIN if company else LeadSource.REFERRAL,
                stage=stage,
                priority=LeadPriority.MEDIUM,
                score=50,
                contact_info={"company": company} if company else {},
                tags=[],
                owner="rayol",
                created_at=datetime(2026, 12, 1, 10, index),
                updated_at=datetime(2026, 12, 1, 10, index),
            )
            for touch_index in range(touches):
                lead.interactions.append(
                    InteractionORM(
                        type="email",
                        date=f"2026-12-0{touch_index + 1}",
                        summary=f"Toque {touch_index + 1}",
                        text="Texto",
                    )
                )
            session.add(lead)
            leads.append(lead)
        await session.commit()
        original_notes = {lead.id: lead.contact_info for lead in leads}

        dry = await run_company_migration(session, apply=False)
        assert dry["mode"] == "dry-run"
        assert dry["companies_created"] == 0
        assert dry["leads_linked"] == 0
        assert dry["companies_to_create"] == 2
        assert dry["leads_to_link"] == 5
        assert len(dry["leads_without_company"]) == 1
        assert dry["companies_existing"] == 0
        company_rows = (await session.execute(select(CompanyORM))).scalars().all()
        assert company_rows == []
        after_dry = {lead.id: lead.company_id for lead in leads}
        assert all(value is None for value in after_dry.values())

        applied = await run_company_migration(session, apply=True)
        assert applied["mode"] == "apply"
        assert applied["companies_created"] == 2
        assert applied["leads_linked"] == 5
        assert applied["leads_already_linked"] == 0
        companies = (await session.execute(select(CompanyORM))).scalars().all()
        assert len(companies) == 2
        by_name = {company.name: company for company in companies}
        assert by_name["Tirolez"].normalized_name == "tirolez"
        tirolez_leads = [lead for lead in leads if lead.company_id == by_name["Tirolez"].id]
        assert len(tirolez_leads) == 4
        assert sum(len(lead.interactions) for lead in tirolez_leads) == 3
        lindoya_leads = [lead for lead in leads if lead.company_id == by_name["Lindoya Verão"].id]
        assert len(lindoya_leads) == 1
        no_company = [lead for lead in leads if lead.name == "Sem Empresa"][0]
        assert no_company.company_id is None
        for lead in leads:
            assert lead.contact_info == original_notes[lead.id]
        first_links = {lead.id: lead.company_id for lead in leads}

        second = await run_company_migration(session, apply=True)
        assert second["companies_created"] == 0
        assert second["leads_linked"] == 0
        assert second["leads_already_linked"] == 5
        assert second["companies_to_create"] == 0
        assert (await session.execute(select(CompanyORM))).scalars().all().__len__() == 2
        for lead in leads:
            assert lead.company_id == first_links[lead.id]

        # Simulate a conflict: a differently linked lead is not overwritten.
        linked = tirolez_leads[0]
        other_company = CompanyORM(name="Outra", normalized_name="outra")
        session.add(other_company)
        await session.commit()
        linked.company_id = other_company.id
        await session.commit()
        conflict_report = await run_company_migration(session, apply=False)
        assert any(
            item["lead_id"] == str(linked.id).replace("-", "")
            for item in conflict_report["conflicts"]
        )
        conflict_apply = await run_company_migration(session, apply=True)
        assert conflict_apply["leads_linked"] == 0
        assert linked.company_id == other_company.id

    await engine.dispose()


@pytest.mark.asyncio
async def test_company_read_endpoints_return_contacts_and_descending_timeline():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        company = CompanyORM(name="Tirolez", normalized_name="tirolez")
        session.add(company)
        await session.flush()
        marcel = LeadORM(
            name="Marcel",
            source=LeadSource.LINKEDIN,
            stage=LeadStage.CONTACTED,
            priority=LeadPriority.MEDIUM,
            score=50,
            company_id=company.id,
            contact_info={"company": "Tirolez", "email": "marcel@example.com"},
            tags=[],
        )
        milene = LeadORM(
            name="Milene",
            source=LeadSource.LINKEDIN,
            stage=LeadStage.PROPOSAL,
            priority=LeadPriority.MEDIUM,
            score=50,
            company_id=company.id,
            contact_info={"company": "Tirolez"},
            tags=[],
        )
        marcel.interactions.append(
            InteractionORM(type="email", date="2026-11-30", summary="Email", text="Texto 1")
        )
        milene.interactions.append(
            InteractionORM(type="linkedin", date="2026-12-02", summary="LinkedIn", text="Texto 2")
        )
        session.add_all([marcel, milene])
        await session.commit()

        listed = await list_companies(db=session)
        assert len(listed["companies"]) == 1
        assert listed["companies"][0]["name"] == "Tirolez"
        assert listed["companies"][0]["contact_count"] == 2
        assert listed["companies"][0]["touch_count"] == 2

        detail = await get_company(company.id, db=session)
        assert detail["company"]["name"] == "Tirolez"
        assert [contact["name"] for contact in detail["contacts"]] == ["Marcel", "Milene"]
        assert detail["contacts"][0]["company_id"] == str(company.id)
        assert [item["date"] for item in detail["timeline"]] == ["2026-12-02", "2026-11-30"]
        assert [item["contact_name"] for item in detail["timeline"]] == ["Milene", "Marcel"]
        assert detail["timeline"][0]["channel"] == "linkedin"

    await engine.dispose()
