"""Phase 3 schema evolution and company-owned negotiation migration."""

import hashlib
import json
from collections import defaultdict
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import Base
from apps.api.models import InteractionORM
from apps.api.services.companies import (
    ensure_company_schema,
    is_potentially_ambiguous,
    normalize_company_name,
)
from packages.core.models.lead import DecisionRole, LeadStage

STAGE_ORDER = {
    "new": 0,
    "contacted": 1,
    "qualified": 2,
    "proposal": 3,
    "won": 4,
}


def _normalize_id(value) -> str | None:
    if value is None:
        return None
    return str(value).replace("-", "")


def _stage_value(value) -> str:
    if value is None:
        return "new"
    if isinstance(value, LeadStage):
        return value.value
    raw = str(value).strip()
    if not raw:
        return "new"
    if raw.lower() in STAGE_ORDER or raw.lower() == "lost":
        return raw.lower()
    try:
        return LeadStage[raw.upper()].value
    except KeyError:
        return "new"


def _parse_datetime(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _clean(value) -> str | None:
    text_value = str(value or "").strip()
    return text_value or None


async def _table_columns(session: AsyncSession, table: str) -> dict[str, tuple]:
    result = await session.execute(text(f"PRAGMA table_info({table})"))
    return {row[1]: tuple(row) for row in result.fetchall()}


async def ensure_phase3_schema(engine) -> None:
    """Add Phase 3 columns and rebuild lead_interactions in place preserving data."""
    await ensure_company_schema(engine)
    async with engine.begin() as conn:
        company_columns = {
            row[1] for row in (await conn.execute(text("PRAGMA table_info(companies)"))).fetchall()
        }
        company_additions = [
            ("sector", "VARCHAR(120)"),
            ("city", "VARCHAR(120)"),
            ("site", "VARCHAR(500)"),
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
        lead_columns = {
            row[1] for row in (await conn.execute(text("PRAGMA table_info(leads)"))).fetchall()
        }
        if lead_columns and "decision_role" not in lead_columns:
            await conn.execute(
                text(
                    "ALTER TABLE leads ADD COLUMN decision_role VARCHAR(20) "
                    "NOT NULL DEFAULT 'other'"
                )
            )

        interaction_info = await _raw_columns(conn, "lead_interactions")
        lead_id_notnull = interaction_info.get("lead_id", (None, None, 0, 0))[3]
        needs_rebuild = bool(interaction_info) and (
            "company_id" not in interaction_info
            or "author" not in interaction_info
            or bool(lead_id_notnull)
        )
        if needs_rebuild:
            old_columns = set(interaction_info)
            old_count = int(
                (await conn.execute(text("SELECT COUNT(*) FROM lead_interactions"))).scalar_one()
            )
            # Persist a read-only-style audit backup of the legacy table before rebuilding.
            await conn.execute(text("DROP TABLE IF EXISTS lead_interactions_backup_p3"))
            await conn.execute(
                text(
                    "CREATE TABLE lead_interactions_backup_p3 AS " "SELECT * FROM lead_interactions"
                )
            )
            backup_count = int(
                (
                    await conn.execute(text("SELECT COUNT(*) FROM lead_interactions_backup_p3"))
                ).scalar_one()
            )
            if backup_count != old_count:
                raise RuntimeError("lead_interactions backup count mismatch")
            await conn.execute(text("DROP INDEX IF EXISTS ix_lead_interactions_lead_id"))
            await conn.execute(text("DROP INDEX IF EXISTS ix_lead_interactions_company_date"))
            await conn.execute(
                text("ALTER TABLE lead_interactions RENAME TO lead_interactions_legacy_p3")
            )
            await conn.run_sync(
                lambda sync_conn: InteractionORM.__table__.create(sync_conn, checkfirst=True)
            )
            company_expr = "company_id" if "company_id" in old_columns else "NULL"
            author_expr = "author" if "author" in old_columns else "NULL"
            summary_expr = "summary" if "summary" in old_columns else "NULL"
            text_expr = "text" if "text" in old_columns else "''"
            await conn.execute(
                text(
                    "INSERT INTO lead_interactions "
                    "(id, lead_id, company_id, type, summary, text, date, author, created_at) "
                    f"SELECT id, lead_id, {company_expr}, type, {summary_expr}, "
                    f"{text_expr}, date, {author_expr}, created_at "
                    "FROM lead_interactions_legacy_p3"
                )
            )
            new_count = int(
                (await conn.execute(text("SELECT COUNT(*) FROM lead_interactions"))).scalar_one()
            )
            if new_count != old_count:
                raise RuntimeError(
                    f"lead_interactions integrity check failed: {new_count} != {old_count}"
                )
            fk_rows = (await conn.execute(text("PRAGMA foreign_key_check"))).fetchall()
            if fk_rows:
                raise RuntimeError(f"lead_interactions foreign key check failed: {fk_rows}")
            await conn.execute(text("DROP TABLE lead_interactions_legacy_p3"))

        await conn.run_sync(Base.metadata.create_all)
        for index_sql in (
            "CREATE INDEX IF NOT EXISTS ix_companies_stage ON companies (stage)",
            "CREATE INDEX IF NOT EXISTS ix_companies_archived_at ON companies (archived_at)",
            "CREATE INDEX IF NOT EXISTS ix_lead_interactions_lead_id "
            "ON lead_interactions (lead_id)",
            "CREATE INDEX IF NOT EXISTS ix_lead_interactions_company_date "
            "ON lead_interactions (company_id, date)",
        ):
            await conn.execute(text(index_sql))


async def _raw_columns(conn, table: str) -> dict[str, tuple]:
    result = await conn.execute(text(f"PRAGMA table_info({table})"))
    return {row[1]: tuple(row) for row in result.fetchall()}


async def _load_phase3_data(session: AsyncSession) -> dict:
    lead_columns = await _table_columns(session, "leads")
    if not lead_columns:
        raise ValueError("leads table not found")
    company_columns = await _table_columns(session, "companies")
    interaction_columns = await _table_columns(session, "lead_interactions")

    def company_col(name: str) -> str:
        return name if name in company_columns else f"NULL AS {name}"

    company_rows = []
    if company_columns:
        result = await session.execute(
            text(
                "SELECT id, name, normalized_name, "
                f"{company_col('sector')}, {company_col('city')}, {company_col('site')}, "
                f"{company_col('stage')}, {company_col('owner')}, "
                f"{company_col('estimated_value')}, {company_col('next_action_date')}, "
                f"{company_col('next_message')}, {company_col('next_touch_date')}, "
                f"{company_col('archived_at')} FROM companies ORDER BY name, id"
            )
        )
        company_rows = result.fetchall()

    lead_company_expr = "company_id" if "company_id" in lead_columns else "NULL AS company_id"
    decision_expr = "decision_role" if "decision_role" in lead_columns else "NULL AS decision_role"
    result = await session.execute(
        text(
            "SELECT id, name, contact_info, "
            f"{lead_company_expr}, stage, owner, estimated_value, "
            f"next_action_date, next_message, updated_at, created_at, {decision_expr} "
            "FROM leads ORDER BY created_at, id"
        )
    )
    lead_rows = result.fetchall()

    touch_counts: dict[str, int] = defaultdict(int)
    backfill_counts: dict[str, int] = defaultdict(int)
    if interaction_columns:
        result = await session.execute(
            text("SELECT lead_id, COUNT(*) FROM lead_interactions GROUP BY lead_id")
        )
        touch_counts = {_normalize_id(row[0]): int(row[1]) for row in result.fetchall()}
        if "company_id" in interaction_columns:
            result = await session.execute(
                text(
                    "SELECT lead_id, COUNT(*) FROM lead_interactions "
                    "WHERE company_id IS NULL GROUP BY lead_id"
                )
            )
        else:
            result = await session.execute(
                text("SELECT lead_id, COUNT(*) FROM lead_interactions GROUP BY lead_id")
            )
        backfill_counts = {_normalize_id(row[0]): int(row[1]) for row in result.fetchall()}

    leads: list[dict] = []
    for row in lead_rows:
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
                "contact_info": contact_info,
                "company_text": _clean(contact_info.get("company")) or "",
                "company_id": _normalize_id(row[3]),
                "stage": _stage_value(row[4]),
                "owner": _clean(row[5]),
                "estimated_value": float(row[6]) if row[6] is not None else None,
                "next_action_date": _clean(row[7]),
                "next_message": _clean(row[8]),
                "updated_at": str(row[9] or ""),
                "created_at": str(row[10] or ""),
                "decision_role": row[11],
                "touches": touch_counts.get(lead_id, 0),
                "touches_to_backfill": backfill_counts.get(lead_id, 0),
            }
        )

    companies = []
    for row in company_rows:
        companies.append(
            {
                "id": _normalize_id(row[0]),
                "name": row[1] or "",
                "normalized_name": row[2] or "",
                "sector": _clean(row[3]),
                "city": _clean(row[4]),
                "site": _clean(row[5]),
                "stage": _stage_value(row[6]) if row[6] is not None else None,
                "owner": _clean(row[7]),
                "estimated_value": float(row[8]) if row[8] is not None else None,
                "next_action_date": _clean(row[9]),
                "next_message": _clean(row[10]),
                "next_touch_date": _clean(row[11]),
                "archived_at": str(row[12]) if row[12] is not None else None,
            }
        )
    return {"leads": leads, "companies": companies}


def _pick_reference_contact(contacts: list[dict]) -> dict | None:
    if not contacts:
        return None
    return sorted(
        contacts,
        key=lambda lead: (
            lead.get("updated_at") or "",
            lead.get("created_at") or "",
            lead.get("id") or "",
        ),
        reverse=True,
    )[0]


def _proposed_company_values(company: dict, contacts: list[dict]) -> dict:
    reference = _pick_reference_contact(contacts)
    if contacts:
        stages = [contact.get("stage") or "new" for contact in contacts]
        if all(stage == "lost" for stage in stages):
            stage = "lost"
        else:
            active = [stage for stage in stages if stage != "lost"]
            stage = max(active, key=lambda item: STAGE_ORDER.get(item, 0))
    else:
        stage = company.get("stage") or "new"
    owners = [contact.get("owner") for contact in contacts if contact.get("owner")]
    owner = (
        (reference.get("owner") if reference and reference.get("owner") else None)
        or (owners[0] if owners else None)
        or company.get("owner")
    )
    values = [
        contact.get("estimated_value")
        for contact in contacts
        if contact.get("estimated_value") is not None
    ]
    estimated = max(values) if values else company.get("estimated_value")
    actions = [
        contact.get("next_action_date") for contact in contacts if contact.get("next_action_date")
    ]
    next_action = min(actions) if actions else company.get("next_action_date")
    ref_message = _clean(reference.get("next_message")) if reference else None
    messages = [contact.get("next_message") for contact in contacts if contact.get("next_message")]
    next_message = ref_message or (messages[0] if messages else None) or company.get("next_message")
    contact_info = (reference or {}).get("contact_info") or {}
    sector = company.get("sector") or _clean(contact_info.get("sector"))
    city = company.get("city") or _clean(contact_info.get("city"))
    site = company.get("site") or _clean(contact_info.get("site") or contact_info.get("website"))
    return {
        "sector": sector,
        "city": city,
        "site": site,
        "stage": stage,
        "owner": owner,
        "estimated_value": estimated,
        "next_action_date": next_action,
        "next_message": next_message,
        "next_touch_date": company.get("next_touch_date"),
        "archived_at": company.get("archived_at"),
    }


def _canonical_payload(plan: dict) -> dict:
    return {
        "companies": plan["companies"],
        "leads_without_company": plan["leads_without_company"],
        "ambiguous_groups": plan["ambiguous_groups"],
        "touches": plan["touches"],
        "divergences": plan["divergences"],
        "conflicts": plan["conflicts"],
    }


def _compute_plan_hash(plan: dict) -> str:
    raw = json.dumps(
        _canonical_payload(plan), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def load_phase3_plan(session: AsyncSession) -> dict:
    """Read-only Phase 3 plan with divergences, touches backfill and stable hash."""
    data = await _load_phase3_data(session)
    leads_by_company: dict[str, list[dict]] = defaultdict(list)
    leads_without_company = []
    for lead in data["leads"]:
        if lead.get("company_id"):
            leads_by_company[lead["company_id"]].append(lead)
        else:
            leads_without_company.append(
                {
                    "id": lead["id"],
                    "name": lead["name"],
                    "company_text": lead["company_text"],
                }
            )

    companies_by_id = {company["id"]: company for company in data["companies"]}
    ambiguous_keys: set[str] = set()
    keys = list(companies_by_id.keys())
    normalized_by_id = {
        key: normalize_company_name(
            companies_by_id[key].get("normalized_name") or companies_by_id[key].get("name")
        )
        for key in keys
    }
    ambiguous_pairs = []
    for i, key_a in enumerate(keys):
        for key_b in keys[i + 1 :]:
            if is_potentially_ambiguous(normalized_by_id[key_a], normalized_by_id[key_b]):
                ambiguous_keys.add(key_a)
                ambiguous_keys.add(key_b)
                ambiguous_pairs.append([normalized_by_id[key_a], normalized_by_id[key_b]])

    divergences = []
    conflicts = []
    plan_companies = []
    touches_total = 0
    touches_to_backfill = 0
    unlinked_touches = 0
    for lead in data["leads"]:
        touches_total += lead.get("touches", 0)
        if not lead.get("company_id"):
            unlinked_touches += lead.get("touches", 0)
            continue
        touches_to_backfill += lead.get("touches_to_backfill", 0)

    for company in data["companies"]:
        contacts = leads_by_company.get(company["id"], [])
        proposed = _proposed_company_values(company, contacts)
        company_divergences = []
        for field in ("stage", "owner", "estimated_value", "next_action_date", "next_message"):
            proposed_value = proposed.get(field)
            differing = [
                {
                    "id": contact["id"],
                    "name": contact["name"],
                    "value": contact.get(field),
                }
                for contact in contacts
                if contact.get(field) != proposed_value
            ]
            if differing:
                company_divergences.append(
                    {
                        "field": field,
                        "proposed": proposed_value,
                        "contacts": differing,
                    }
                )
        for divergence in company_divergences:
            divergences.append(
                {
                    "company_id": company["id"],
                    "company_name": company["name"],
                    **divergence,
                }
            )
        plan_companies.append(
            {
                "id": company["id"],
                "name": company["name"],
                "normalized_name": company["normalized_name"],
                "proposed": proposed,
                "contacts": [
                    {
                        "id": contact["id"],
                        "name": contact["name"],
                        "decision_role": contact.get("decision_role") or "other",
                        "touches": contact.get("touches", 0),
                    }
                    for contact in contacts
                ],
                "touches": sum(contact.get("touches", 0) for contact in contacts),
                "needs_review": company["id"] in ambiguous_keys,
                "divergent_fields": [item["field"] for item in company_divergences],
            }
        )

    plan = {
        "companies": plan_companies,
        "leads_without_company": leads_without_company,
        "ambiguous_groups": ambiguous_pairs,
        "divergences": divergences,
        "conflicts": conflicts,
        "touches": {
            "total": touches_total,
            "to_backfill_company_id": touches_to_backfill,
            "unlinked_company_null": unlinked_touches,
        },
    }
    plan["plan_hash"] = _compute_plan_hash(plan)
    return plan


async def apply_phase3_plan(session: AsyncSession, plan: dict) -> dict:
    """Apply canonical company fields, mirror contacts and backfill touch company_id."""
    now = datetime.utcnow()
    contacts_synced = 0
    for item in plan["companies"]:
        proposed = item["proposed"]
        stage = LeadStage(proposed.get("stage") or "new")
        await session.execute(
            text(
                "UPDATE companies SET sector = :sector, city = :city, site = :site, "
                "stage = :stage, owner = :owner, estimated_value = :estimated_value, "
                "next_action_date = :next_action_date, next_message = :next_message, "
                "next_touch_date = :next_touch_date, archived_at = :archived_at, "
                "updated_at = :updated_at WHERE normalized_name = :normalized_name"
            ),
            {
                "sector": proposed.get("sector"),
                "city": proposed.get("city"),
                "site": proposed.get("site"),
                "stage": stage.name,
                "owner": proposed.get("owner"),
                "estimated_value": proposed.get("estimated_value"),
                "next_action_date": proposed.get("next_action_date"),
                "next_message": proposed.get("next_message"),
                "next_touch_date": proposed.get("next_touch_date"),
                "archived_at": _parse_datetime(proposed.get("archived_at")),
                "updated_at": now,
                "normalized_name": item["normalized_name"],
            },
        )
        for contact in item.get("contacts") or []:
            result = await session.execute(
                text(
                    "UPDATE leads SET stage = :stage, owner = :owner, "
                    "estimated_value = :estimated_value, "
                    "next_action_date = :next_action_date, "
                    "next_message = :next_message WHERE id = :id"
                ),
                {
                    "stage": stage.name,
                    "owner": proposed.get("owner"),
                    "estimated_value": proposed.get("estimated_value"),
                    "next_action_date": proposed.get("next_action_date"),
                    "next_message": proposed.get("next_message"),
                    "id": contact["id"],
                },
            )
            contacts_synced += int(result.rowcount or 0)
        await session.execute(
            text(
                "UPDATE leads SET decision_role = 'other' "
                "WHERE company_id IN (SELECT id FROM companies WHERE normalized_name = :name) "
                "AND (decision_role IS NULL OR decision_role = '' OR decision_role NOT IN "
                "('decision_maker', 'influencer', 'user', 'other'))"
            ),
            {"name": item["normalized_name"]},
        )
    await session.flush()
    allowed_roles = ", ".join(f"'{role.value}'" for role in DecisionRole)
    await session.execute(
        text(
            "UPDATE leads SET decision_role = 'other' "
            f"WHERE decision_role IS NULL OR decision_role = '' OR decision_role NOT IN ({allowed_roles})"
        )
    )
    result = await session.execute(
        text(
            "UPDATE lead_interactions SET company_id = ("
            "SELECT company_id FROM leads WHERE CAST(leads.id AS TEXT) = "
            "CAST(lead_interactions.lead_id AS TEXT)) "
            "WHERE company_id IS NULL AND lead_id IS NOT NULL"
        )
    )
    touches_backfilled = int(result.rowcount or 0)
    await session.commit()
    return {
        "mode": "apply",
        "plan_hash": plan.get("plan_hash"),
        "companies_checked": len(plan["companies"]),
        "contacts_synced": contacts_synced,
        "touches_backfilled": touches_backfilled,
        "divergences": plan["divergences"],
        "leads_without_company": plan["leads_without_company"],
        "ambiguous_groups": plan["ambiguous_groups"],
        "touches": plan["touches"],
    }


def report_for_dry_run(plan: dict) -> dict:
    return {"mode": "dry-run", **plan}
