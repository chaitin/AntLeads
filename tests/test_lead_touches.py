"""Tests for lead LinkedIn/site/next_message and unified touch history."""

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from apps.api.database import Base
from apps.api.routes.leads import add_interaction, create_lead, update_lead
from packages.core.models.lead import ContactInfo, InteractionType, normalize_linkedin_url
from packages.core.schemas.lead import (
    InteractionCreateRequest,
    LeadCreateRequest,
    LeadUpdateRequest,
)


def _request():
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "session": {},
        }
    )


def test_normalize_linkedin_url_variants():
    assert (
        normalize_linkedin_url("linkedin.com/in/cesar-dib-50bab532")
        == "https://www.linkedin.com/in/cesar-dib-50bab532"
    )
    assert normalize_linkedin_url("www.linkedin.com/in/ana") == "https://www.linkedin.com/in/ana"
    assert (
        normalize_linkedin_url("https://linkedin.com/in/ana") == "https://www.linkedin.com/in/ana"
    )
    assert normalize_linkedin_url("http://linkedin.com/in/ana") == "https://www.linkedin.com/in/ana"
    assert (
        normalize_linkedin_url("https://www.linkedin.com/in/ana")
        == "https://www.linkedin.com/in/ana"
    )
    assert normalize_linkedin_url("  linkedin.com/in/ana  ") == "https://www.linkedin.com/in/ana"
    assert normalize_linkedin_url(None) is None
    assert ContactInfo(linkedin="linkedin.com/in/ana").linkedin == "https://www.linkedin.com/in/ana"


def test_schema_accepts_new_fields_and_aliases_and_limits_next_message():
    payload = LeadCreateRequest(
        name="Ana",
        source="linkedin",
        contact_info={
            "linkedin": "linkedin.com/in/ana",
            "site": "https://acme.shop",
            "aniversario": "16 de outubro",
        },
        proximaMensagem="Follow up tomorrow",
        toques=[
            {
                "canal": "linkedin_inmail",
                "data": "2026-12-21",
                "resumo": "InMail enviado",
                "texto": "Texto completo do toque",
            }
        ],
    )
    assert payload.next_message == "Follow up tomorrow"
    assert payload.contact_info.linkedin == "https://www.linkedin.com/in/ana"
    assert payload.contact_info.site == "https://acme.shop"
    assert payload.contact_info.aniversario == "16 de outubro"
    assert payload.touches[0].type == InteractionType.LINKEDIN_INMAIL
    assert payload.touches[0].summary == "InMail enviado"
    assert payload.touches[0].text == "Texto completo do toque"

    with pytest.raises(ValidationError):
        LeadCreateRequest(name="Ana", source="referral", next_message="x" * 2001)


@pytest.mark.asyncio
async def test_create_update_and_add_touch_persist_unified_history():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        created = await create_lead(
            LeadCreateRequest(
                name="Ana LinkedIn",
                source="linkedin",
                contact_info={
                    "linkedin": "https://www.linkedin.com/in/ana",
                    "site": "https://acme.shop",
                    "aniversario": "16 de outubro",
                },
                next_message="Enviar proposta",
                touches=[
                    {
                        "canal": "linkedin",
                        "data": "2026-12-20",
                        "resumo": "Conexão aceita",
                        "texto": "Primeiro contato",
                    }
                ],
            ),
            _request(),
            db=session,
        )
        assert created.contact_info.linkedin == "https://www.linkedin.com/in/ana"
        assert created.contact_info.site == "https://acme.shop"
        assert created.contact_info.aniversario == "16 de outubro"
        assert created.next_message == "Enviar proposta"
        assert created.model_dump()["proximaMensagem"] == "Enviar proposta"
        assert len(created.interactions) == 1
        assert created.interactions[0].summary == "Conexão aceita"
        assert created.interactions[0].type == InteractionType.LINKEDIN

        updated = await update_lead(
            created.id,
            LeadUpdateRequest(
                next_message="Ligar amanhã",
                touches=[
                    {
                        "channel": "phone",
                        "date": "2026-12-21",
                        "summary": "Ligação",
                        "text": "Cliente pediu retorno",
                    }
                ],
            ),
            db=session,
        )
        assert updated.next_message == "Ligar amanhã"
        assert len(updated.interactions) == 2
        assert updated.interactions[0].type == InteractionType.PHONE
        assert updated.interactions[0].summary == "Ligação"
        assert updated.interactions[1].type == InteractionType.LINKEDIN

        interaction = await add_interaction(
            created.id,
            InteractionCreateRequest(
                type="whatsapp",
                date="2026-12-22",
                summary="Mensagem enviada",
                text="Enviei o orçamento",
            ),
            db=session,
        )
        assert interaction.type == InteractionType.WHATSAPP
        assert interaction.summary == "Mensagem enviada"
        assert interaction.text == "Enviei o orçamento"

    await engine.dispose()


@pytest.mark.asyncio
async def test_sqlite_migration_adds_new_columns_without_losing_data(tmp_path, monkeypatch):
    from apps.api import main

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE leads (id TEXT PRIMARY KEY, stage TEXT, owner TEXT)"))
        await conn.execute(
            text("CREATE TABLE users (username TEXT PRIMARY KEY, is_active BOOLEAN NOT NULL)")
        )
        await conn.execute(
            text(
                "CREATE TABLE lead_interactions "
                "(id TEXT PRIMARY KEY, lead_id TEXT, type TEXT, text TEXT, date TEXT)"
            )
        )
        await conn.execute(
            text("INSERT INTO leads (id, stage, owner) VALUES ('lead-1', 'NEW', 'rayol')")
        )
        await conn.execute(
            text(
                "INSERT INTO lead_interactions "
                "(id, lead_id, type, text, date) "
                "VALUES ('i-1', 'lead-1', 'call', 'Old note', '2026-12-01')"
            )
        )

    monkeypatch.setattr(main, "engine", engine)
    await main.ensure_lead_schema()

    async with engine.begin() as conn:
        lead_columns = {
            row[1] for row in (await conn.execute(text("PRAGMA table_info(leads)"))).fetchall()
        }
        interaction_columns = {
            row[1]
            for row in (await conn.execute(text("PRAGMA table_info(lead_interactions)"))).fetchall()
        }
        old_interaction = (
            await conn.execute(text("SELECT text, summary FROM lead_interactions WHERE id = 'i-1'"))
        ).fetchone()
    assert "next_message" in lead_columns
    assert "summary" in interaction_columns
    assert old_interaction[0] == "Old note"
    assert old_interaction[1] is None
    await engine.dispose()
