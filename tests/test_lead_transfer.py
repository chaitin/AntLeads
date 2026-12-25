"""Tests for lead export/import validation and transactional import."""

from datetime import datetime

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.api.database import Base
from apps.api.models import LeadORM
from apps.api.services.lead_transfer import (
    apply_import_rows,
    apply_mapping,
    compute_updated_record,
    parse_csv_bytes,
    parse_decimal_value,
    suggest_mapping,
    validate_rows,
)


def make_existing_lead():
    return {
        "id": "lead-1",
        "name": "Ana",
        "title": "",
        "company": "Acme",
        "sector": "",
        "city": "",
        "email": "ana@example.com",
        "phone": "",
        "source": "referral",
        "stage": "new",
        "score": 40,
        "value": 500.0,
        "next_action_date": None,
        "owner": "Rayol",
        "tags": [],
        "notes": "",
        "created_at": None,
        "interactions": [{"type": "call", "date": "2026-12-01", "text": "Primeiro contato"}],
    }


def make_row(**overrides):
    row = {
        "_row_number": 2,
        "name": "Ana",
        "email": "ana@example.com",
        "phone": "(11) 99999-8888",
        "title": "Diretora",
        "company": "Acme",
        "sector": "Varejo",
        "city": "São Paulo",
        "source": "Evento",
        "stage": "Novo",
        "score": "80",
        "value": "1000",
        "next_action_date": "2026-01-01",
        "owner": "Rayol",
        "tags": "Enterprise, Canal",
        "notes": "Nova nota",
        "created_at": "",
        "interactions": [],
    }
    row.update(overrides)
    return row


def test_csv_header_other_order_and_accent_variants():
    content = (
        "\ufeffEmpresa;Etapa;  NOME ;e-mail;Valor;Próxima  Ação;Origem;Pontuação;Responsável;Telefone;Cargo;Setor;Cidade;Tags;Notas\n"
        "Acme;Contatado;Ana Souza;ana@example.com;12.500,00;25/12/2026;Indicação;90;Rayol;(11) 99999-8888;Diretora;Varejo;São Paulo;Enterprise, Canal;Notas\n"
    ).encode("utf-8")
    parsed = parse_csv_bytes(content)
    assert parsed["headers"][0] == "Empresa"
    mapping, unrecognized = suggest_mapping(parsed["headers"])
    assert unrecognized == []
    assert mapping["name"] == "NOME"
    assert mapping["email"] == "e-mail"
    mapped = apply_mapping(parsed["rows"], mapping)
    result = validate_rows(mapped, existing_leads=[], responsibles=["Rayol"])
    assert result["summary"]["create"] == 1
    values = result["rows"][0]["values"]
    assert values["name"] == "Ana Souza"
    assert values["email"] == "ana@example.com"
    assert values["company"] == "Acme"
    assert values["stage"] == "contacted"
    assert values["source"] == "referral"
    assert values["value"] == 12500.0
    assert values["next_action_date"] == "2026-12-25"
    assert values["tags"] == ["Enterprise", "Canal"]


def test_dates_both_formats():
    rows = [
        make_row(next_action_date="2026-12-25", email="a@example.com"),
        make_row(_row_number=3, next_action_date="25/12/2026", email="b@example.com"),
    ]
    result = validate_rows(rows, existing_leads=[], responsibles=["Rayol"])
    assert result["summary"]["create"] == 2
    assert [row["values"]["next_action_date"] for row in result["rows"]] == [
        "2026-12-25",
        "2026-12-25",
    ]

    bad = validate_rows(
        [make_row(next_action_date="31/02/2026")], existing_leads=[], responsibles=["Rayol"]
    )
    assert bad["rows"][0]["status"] == "error"
    assert "Data de próxima ação inválida" in bad["rows"][0]["errors"][0]


def test_decimal_values_with_comma_and_dot():
    assert parse_decimal_value("12500") == 12500.0
    assert parse_decimal_value("12.500,00") == 12500.0
    assert parse_decimal_value("12500.00") == 12500.0
    result = validate_rows(
        [make_row(value="12.500,00", email="v@example.com")],
        existing_leads=[],
        responsibles=["Rayol"],
    )
    assert result["rows"][0]["values"]["value"] == 12500.0
    negative = validate_rows([make_row(value="-10")], existing_leads=[], responsibles=["Rayol"])
    assert negative["rows"][0]["status"] == "error"
    assert "Valor inválido" in negative["rows"][0]["errors"][0]


def test_invalid_stage_returns_row_error():
    result = validate_rows([make_row(stage="Talvez")], existing_leads=[], responsibles=["Rayol"])
    assert result["summary"]["error"] == 1
    assert result["rows"][0]["status"] == "error"
    assert "Etapa inválida" in result["rows"][0]["errors"][0]


def test_duplicate_modes_ignore_update_empty_and_overwrite():
    existing = [make_existing_lead()]
    row = make_row(
        interactions=[{"tipo": "Ligação", "data": "2026-12-01", "texto": "Primeiro contato"}]
    )

    ignored = validate_rows(
        [row], existing_leads=existing, responsibles=["Rayol"], duplicate_mode="ignore"
    )
    assert ignored["summary"]["ignore"] == 1
    assert ignored["rows"][0]["status"] == "ignore"

    update_empty = validate_rows(
        [row], existing_leads=existing, responsibles=["Rayol"], duplicate_mode="update_empty"
    )
    assert update_empty["summary"]["update"] == 1
    assert update_empty["rows"][0]["action"] == "update_empty"
    merged_empty = compute_updated_record(existing[0], update_empty["rows"][0])
    assert merged_empty["title"] == "Diretora"
    assert merged_empty["notes"] == "Nova nota"
    assert merged_empty["name"] == "Ana"
    assert merged_empty["company"] == "Acme"
    assert merged_empty["value"] == 500.0

    overwrite = validate_rows(
        [row], existing_leads=existing, responsibles=["Rayol"], duplicate_mode="overwrite"
    )
    assert overwrite["summary"]["update"] == 1
    assert overwrite["rows"][0]["action"] == "overwrite"
    merged_overwrite = compute_updated_record(existing[0], overwrite["rows"][0])
    assert merged_overwrite["name"] == "Ana"
    assert merged_overwrite["company"] == "Acme"
    assert merged_overwrite["value"] == 1000.0
    assert merged_overwrite["stage"] == "new"
    assert merged_overwrite["notes"] == "Nova nota"


def test_json_interactions_are_appended_without_exact_duplicates():
    existing = [make_existing_lead()]
    row = make_row(
        interactions=[
            {"tipo": "Ligação", "data": "2026-12-01", "texto": "Primeiro contato"},
            {"tipo": "Reunião", "data": "02/12/2026", "texto": "Apresentação"},
        ]
    )
    result = validate_rows(
        [row], existing_leads=existing, responsibles=["Rayol"], duplicate_mode="update_empty"
    )
    values = result["rows"][0]["values"]
    assert len(values["interactions"]) == 2
    merged = compute_updated_record(existing[0], result["rows"][0])
    assert len(merged["interactions"]) == 2
    assert merged["interactions"][1]["text"] == "Apresentação"


@pytest.mark.asyncio
async def test_import_failure_in_the_middle_rolls_back_everything():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    rows = validate_rows(
        [
            make_row(email="first@example.com", name="First Lead"),
            make_row(_row_number=3, email="second@example.com", name="Second Lead"),
        ],
        existing_leads=[],
        responsibles=["Rayol"],
    )["rows"]

    calls = {"count": 0}

    def fail_second_insert(mapper, connection, target):
        calls["count"] += 1
        if target.name == "Second Lead":
            raise RuntimeError("simulated database failure")

    event.listen(LeadORM, "before_insert", fail_second_insert)
    try:
        async with session_factory() as session:
            with pytest.raises(RuntimeError):
                await apply_import_rows(session, rows, {}, datetime.utcnow())
                await session.commit()
            await session.rollback()

        async with session_factory() as session:
            result = await session.execute(select(func.count()).select_from(LeadORM))
            assert result.scalar_one() == 0
    finally:
        event.remove(LeadORM, "before_insert", fail_second_insert)
        await engine.dispose()


def test_missing_score_uses_scoring_algorithm():
    result = validate_rows(
        [
            make_row(
                score="",
                source="Indicação",
                value="50000",
                email="score@example.com",
                title="Diretora",
                phone="(11) 99999-8888",
            )
        ],
        existing_leads=[],
        responsibles=["Rayol"],
    )
    values = result["rows"][0]["values"]
    assert values["score"] == 75


def test_new_import_columns_are_recognized_validated_and_mapped():
    content = (
        "\ufeffNome;Empresa;Etapa;LinkedIn;Site;Aniversário;Próxima mensagem;Próximo toque;"
        "Papel na decisão;Conexão sem mensagem;Responsável\n"
        "Ana Souza;Acme;Novo;linkedin.com/in/ana;https://acme.example;16 de outubro;"
        "Enviar proposta;2026-12-31;decision_maker;sim;Rayol\n"
    ).encode("utf-8")
    parsed = parse_csv_bytes(content)
    mapping, unrecognized = suggest_mapping(parsed["headers"])
    assert unrecognized == []
    for field in (
        "linkedin",
        "site",
        "aniversario",
        "next_message",
        "next_touch_date",
        "decision_role",
        "conexao_sem_mensagem",
    ):
        assert mapping[field] is not None
    mapped = apply_mapping(parsed["rows"], mapping)
    result = validate_rows(mapped, existing_leads=[], responsibles=["Rayol"])
    assert result["summary"]["create"] == 1
    values = result["rows"][0]["values"]
    assert values["linkedin"] == "https://www.linkedin.com/in/ana"
    assert values["site"] == "https://acme.example"
    assert values["aniversario"] == "16 de outubro"
    assert values["next_message"] == "Enviar proposta"
    assert values["next_touch_date"] == "2026-12-31"
    assert values["decision_role"] == "decision_maker"
    assert values["conexao_sem_mensagem"] == "sim"

    bad = validate_rows(
        [
            make_row(
                next_message="x" * 2001,
                next_touch_date="31/02/2026",
                decision_role="chefe",
                company="",
                email="bad@example.com",
            )
        ],
        existing_leads=[],
        responsibles=["Rayol"],
    )
    assert bad["summary"]["error"] == 1
    errors = " | ".join(bad["rows"][0]["errors"])
    assert "Próxima mensagem inválida" in errors
    assert "Data de próximo toque inválida" in errors
    assert "Papel na decisão inválido" in errors

    no_company = validate_rows(
        [make_row(company="", next_touch_date="2026-12-31", email="solo@example.com")],
        existing_leads=[],
        responsibles=["Rayol"],
    )
    assert no_company["summary"]["create"] == 1
    assert any(
        "Próximo toque é campo da empresa" in warning
        for warning in no_company["rows"][0]["warnings"]
    )


@pytest.mark.asyncio
async def test_import_persists_new_contact_company_fields_and_decision_role():
    from apps.api.models import CompanyORM

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    rows = validate_rows(
        [
            make_row(
                name="Ana Nova",
                email="ana.nova@example.com",
                company="Acme",
                linkedin="linkedin.com/in/ana-nova",
                site="https://acme.example",
                aniversario="16 de outubro",
                next_message="Enviar proposta",
                next_touch_date="2026-12-31",
                decision_role="influencer",
                conexao_sem_mensagem="não",
                interactions=[],
            )
        ],
        existing_leads=[],
        responsibles=["Rayol"],
    )["rows"]
    async with session_factory() as session:
        await apply_import_rows(session, rows, {}, datetime.utcnow())
        await session.commit()
        lead = (await session.execute(select(LeadORM))).scalar_one()
        company = (await session.execute(select(CompanyORM))).scalar_one()
        assert lead.contact_info["linkedin"] == "https://www.linkedin.com/in/ana-nova"
        assert lead.contact_info["site"] == "https://acme.example"
        assert lead.contact_info["aniversario"] == "16 de outubro"
        assert lead.contact_info["conexao_sem_mensagem"] == "não"
        assert lead.decision_role == "influencer"
        assert lead.next_message == "Enviar proposta"
        assert lead.owner == "Rayol"
        assert company.owner == "Rayol"
        assert company.site == "https://acme.example"
        assert company.next_message == "Enviar proposta"
        assert company.next_touch_date == "2026-12-31"
    await engine.dispose()
