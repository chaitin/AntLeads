"""Company grouping helpers and idempotent CompanyORM migration (Phase 2)."""

import json
import re
import unicodedata
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from apps.api.database import Base
from apps.api.models import CompanyORM, LeadORM

CORPORATE_SUFFIXES = {"ltda", "sa", "eireli", "me", "epp", "holding", "grupo", "group"}


def normalize_company_name(value: str | None) -> str:
    """Normalize a company name exactly like the Phase 1 frontend grouping."""
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKD", str(value))
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", normalized).strip().lower()


def _review_base_name(normalized: str) -> str:
    tokens = normalized.split(" ")
    while len(tokens) > 1 and tokens[-1] in CORPORATE_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def is_potentially_ambiguous(a: str, b: str) -> bool:
    """Flag similar names for human review only; never used to merge groups."""
    if not a or not b or a == b:
        return False
    if _review_base_name(a) == _review_base_name(b):
        return True
    return a.startswith(f"{b} ") or b.startswith(f"{a} ")


def _normalize_id(value) -> str | None:
    if value is None:
        return None
    return str(value).replace("-", "")


def _clean_company(value) -> str:
    return str(value or "").strip()


def build_company_migration_plan(leads: list[dict], existing_companies: list[dict]) -> dict:
    """Pure planning function for dry-run and apply (no database access)."""
    existing_by_norm = {
        company["normalized_name"]: company
        for company in existing_companies
        if company.get("normalized_name")
    }
    existing_ids = {_normalize_id(company.get("id")): company for company in existing_companies}
    groups: dict[str, list[dict]] = {}
    leads_without_company: list[dict] = []

    for lead in leads:
        company = _clean_company(lead.get("company"))
        key = normalize_company_name(company)
        if not key:
            leads_without_company.append(
                {"id": str(lead.get("id")), "name": lead.get("name") or ""}
            )
            continue
        groups.setdefault(key, []).append(lead)

    ambiguous_keys: set[str] = set()
    ambiguous_pairs: list[tuple[str, str]] = []
    keys = list(groups.keys())
    for i, key_a in enumerate(keys):
        for key_b in keys[i + 1 :]:
            if is_potentially_ambiguous(key_a, key_b):
                ambiguous_keys.add(key_a)
                ambiguous_keys.add(key_b)
                ambiguous_pairs.append((key_a, key_b))

    companies: list[dict] = []
    conflicts: list[dict] = []
    leads_to_link = 0
    leads_already_linked = 0
    for key, group_leads in groups.items():
        counts: dict[str, int] = {}
        for lead in group_leads:
            variant = _clean_company(lead.get("company"))
            counts[variant] = counts.get(variant, 0) + 1
        variants = list(counts.keys())
        chosen_name = variants[0]
        chosen_count = counts[chosen_name]
        for variant in variants[1:]:
            if counts[variant] > chosen_count:
                chosen_name = variant
                chosen_count = counts[variant]
        existing = existing_by_norm.get(key)
        company_id = _normalize_id(existing.get("id")) if existing else None
        name = existing.get("name") if existing else chosen_name
        contact_ids: list[str] = []
        contact_names: list[str] = []
        for lead in group_leads:
            lead_id = _normalize_id(lead.get("id"))
            contact_ids.append(lead_id)
            contact_names.append(lead.get("name") or "")
            current_company_id = _normalize_id(lead.get("company_id"))
            if current_company_id is None:
                leads_to_link += 1
            elif company_id is not None and current_company_id == company_id:
                leads_already_linked += 1
            else:
                linked_company = existing_ids.get(current_company_id)
                conflicts.append(
                    {
                        "lead_id": lead_id,
                        "lead_name": lead.get("name") or "",
                        "current_company_id": current_company_id,
                        "current_company_name": (
                            linked_company.get("name") if linked_company else None
                        ),
                        "expected_normalized_name": key,
                        "expected_company_name": name,
                    }
                )
        companies.append(
            {
                "id": company_id,
                "name": name,
                "normalized_name": key,
                "variants": variants,
                "contacts": len(group_leads),
                "contact_ids": contact_ids,
                "contact_names": contact_names,
                "touches": sum(int(lead.get("touches") or 0) for lead in group_leads),
                "existing": existing is not None,
                "needs_review": key in ambiguous_keys,
            }
        )

    companies.sort(key=lambda item: (item["name"].casefold(), item["normalized_name"]))
    company_by_key = {item["normalized_name"]: item for item in companies}
    ambiguous_groups = [
        {
            "normalized_names": [key_a, key_b],
            "companies": [
                {
                    "name": company_by_key[key]["name"],
                    "normalized_name": key,
                    "variants": company_by_key[key]["variants"],
                }
                for key in (key_a, key_b)
            ],
        }
        for key_a, key_b in ambiguous_pairs
    ]

    return {
        "companies": companies,
        "leads_without_company": leads_without_company,
        "ambiguous_groups": ambiguous_groups,
        "conflicts": conflicts,
        "leads_to_link": leads_to_link,
        "leads_already_linked": leads_already_linked,
    }


async def _table_columns(session: AsyncSession, table: str) -> set[str]:
    result = await session.execute(text(f"PRAGMA table_info({table})"))
    return {row[1] for row in result.fetchall()}


async def _load_migration_data(session: AsyncSession) -> tuple[list[dict], list[dict], bool]:
    lead_columns = await _table_columns(session, "leads")
    if not lead_columns:
        raise ValueError("leads table not found")
    company_expr = "company_id" if "company_id" in lead_columns else "NULL AS company_id"
    result = await session.execute(
        text(
            f"SELECT id, name, contact_info, {company_expr}, created_at "
            "FROM leads ORDER BY created_at, id"
        )
    )
    raw_leads = result.fetchall()

    touch_counts: dict[str, int] = {}
    if await _table_columns(session, "lead_interactions"):
        result = await session.execute(
            text("SELECT lead_id, COUNT(*) FROM lead_interactions GROUP BY lead_id")
        )
        touch_counts = {_normalize_id(row[0]): int(row[1]) for row in result.fetchall()}

    leads: list[dict] = []
    for row in raw_leads:
        contact_info = row[2]
        if isinstance(contact_info, str):
            try:
                contact_info = json.loads(contact_info)
            except json.JSONDecodeError:
                contact_info = {}
        contact_info = contact_info if isinstance(contact_info, dict) else {}
        lead_id = _normalize_id(row[0])
        leads.append(
            {
                "id": lead_id,
                "name": row[1] or "",
                "company": contact_info.get("company") or "",
                "company_id": _normalize_id(row[3]),
                "touches": touch_counts.get(lead_id, 0),
                "created_at": str(row[4] or ""),
            }
        )

    existing: list[dict] = []
    if await _table_columns(session, "companies"):
        result = await session.execute(text("SELECT id, name, normalized_name FROM companies"))
        existing = [
            {
                "id": _normalize_id(row[0]),
                "name": row[1] or "",
                "normalized_name": row[2] or "",
            }
            for row in result.fetchall()
        ]
    return leads, existing, "company_id" in lead_columns


def _format_report(plan: dict, mode: str, created: int, linked: int) -> dict:
    companies = []
    for item in plan["companies"]:
        companies.append(
            {
                "id": item.get("id"),
                "name": item["name"],
                "normalized_name": item["normalized_name"],
                "variants": item["variants"],
                "contacts": item["contacts"],
                "contact_names": item["contact_names"],
                "touches": item["touches"],
                "existing": item["existing"],
                "needs_review": item["needs_review"],
            }
        )
    companies_to_create = sum(1 for item in plan["companies"] if not item["existing"])
    return {
        "mode": mode,
        "companies_created": created,
        "companies_to_create": companies_to_create,
        "companies_existing": sum(1 for item in plan["companies"] if item["existing"]),
        "leads_linked": linked,
        "leads_to_link": plan["leads_to_link"],
        "leads_already_linked": plan["leads_already_linked"],
        "leads_without_company": plan["leads_without_company"],
        "ambiguous_groups": plan["ambiguous_groups"],
        "conflicts": plan["conflicts"],
        "companies": companies,
    }


async def run_company_migration(session: AsyncSession, apply: bool = False) -> dict:
    """Build a migration report; with apply=True persist companies and link leads."""
    leads, existing_companies, has_company_column = await _load_migration_data(session)
    plan = build_company_migration_plan(leads, existing_companies)
    if not apply:
        return _format_report(plan, "dry-run", created=0, linked=0)
    if not has_company_column:
        raise RuntimeError("company_id column is missing; run schema migration before --apply")

    companies_by_norm = {
        company.normalized_name: company
        for company in (await session.execute(select(CompanyORM))).scalars().all()
    }
    leads_by_id = {
        _normalize_id(lead.id): lead
        for lead in (await session.execute(select(LeadORM).options(noload(LeadORM.interactions))))
        .scalars()
        .all()
    }
    now = datetime.utcnow()
    created = 0
    linked = 0
    for item in plan["companies"]:
        company = companies_by_norm.get(item["normalized_name"])
        if company is None:
            company = CompanyORM(
                name=item["name"],
                normalized_name=item["normalized_name"],
                created_at=now,
                updated_at=now,
            )
            session.add(company)
            await session.flush()
            companies_by_norm[item["normalized_name"]] = company
            created += 1
        item["id"] = str(company.id)
        for lead_id in item["contact_ids"]:
            lead = leads_by_id.get(lead_id)
            if lead is None or lead.company_id is not None:
                continue
            lead.company_id = company.id
            linked += 1
    await session.commit()
    return _format_report(plan, "apply", created=created, linked=linked)


async def ensure_company_schema(engine) -> None:
    """Create companies table and company/contact compatibility columns without data loss."""
    async with engine.begin() as conn:
        lead_columns = {
            row[1] for row in (await conn.execute(text("PRAGMA table_info(leads)"))).fetchall()
        }
        if lead_columns and "company_id" not in lead_columns:
            await conn.run_sync(
                lambda sync_conn: CompanyORM.__table__.create(sync_conn, checkfirst=True)
            )
            await conn.execute(text("ALTER TABLE leads ADD COLUMN company_id CHAR(32)"))
        if lead_columns and "decision_role" not in lead_columns:
            await conn.execute(
                text(
                    "ALTER TABLE leads ADD COLUMN decision_role VARCHAR(20) "
                    "NOT NULL DEFAULT 'other'"
                )
            )
        await conn.run_sync(Base.metadata.create_all)
        company_columns = {
            row[1] for row in (await conn.execute(text("PRAGMA table_info(companies)"))).fetchall()
        }
        company_additions = [
            ("sector", "VARCHAR(120)"),
            ("city", "VARCHAR(120)"),
            ("site", "VARCHAR(500)"),
            ("linkedin", "VARCHAR(500)"),
            ("stage", "VARCHAR(20) NOT NULL DEFAULT 'NEW'"),
            ("owner", "VARCHAR(120)"),
            ("estimated_value", "FLOAT"),
            ("next_action_date", "VARCHAR(10)"),
            ("next_message", "TEXT"),
            ("next_touch_date", "VARCHAR(10)"),
            ("archived_at", "DATETIME"),
        ]
        for name, ddl in company_additions:
            if company_columns and name not in company_columns:
                await conn.execute(text(f"ALTER TABLE companies ADD COLUMN {name} {ddl}"))
        await conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_leads_company_id ON leads (company_id)")
        )
