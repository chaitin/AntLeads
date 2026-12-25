"""Administrative CLI helpers (bootstrap admin without static passwords)."""

import argparse
import asyncio
import getpass
import json
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.database import AsyncSessionLocal, init_db
from apps.api.models import UserORM
from apps.api.security import hash_password

MIN_PASSWORD_LENGTH = 8


async def create_admin(session: AsyncSession, username: str, password: str) -> UserORM:
    """Create an admin user that must change the password on first login."""
    normalized = username.strip().lower()
    if not normalized:
        raise ValueError("username is required")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    existing = await session.execute(
        select(UserORM).where(func.lower(UserORM.username) == normalized)
    )
    if existing.scalar_one_or_none() is not None:
        raise ValueError(f"user already exists: {normalized}")
    user = UserORM(
        username=normalized,
        password_hash=hash_password(password),
        is_admin=True,
        is_active=True,
        must_change_password=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


def _prompt_password() -> str:
    first = getpass.getpass("Password: ")
    second = getpass.getpass("Confirm password: ")
    if first != second:
        raise ValueError("passwords do not match")
    return first


async def _run_create_admin(username: str) -> None:
    await init_db()
    async with AsyncSessionLocal() as session:
        password = _prompt_password()
        user = await create_admin(session, username, password)
        print(f"Admin user created: {user.username}. Password change is required on first login.")


async def _run_migrate_companies(apply: bool) -> None:
    from apps.api.database import engine
    from apps.api.services.companies import ensure_company_schema, run_company_migration

    if apply:
        await ensure_company_schema(engine)
    async with AsyncSessionLocal() as session:
        report = await run_company_migration(session, apply=apply)
    print(json.dumps(report, indent=2, ensure_ascii=False))


async def _run_migrate_phase3(
    dry_run: bool, report_file: str | None, confirm_report: str | None
) -> None:
    from apps.api.database import engine
    from apps.api.services.company_migration import (
        apply_phase3_plan,
        ensure_phase3_schema,
        load_phase3_plan,
        report_for_dry_run,
    )

    if dry_run:
        if not report_file:
            raise ValueError("--report-file is required with --dry-run")
        async with AsyncSessionLocal() as session:
            plan = await load_phase3_plan(session)
        report = report_for_dry_run(plan)
        target = Path(report_file)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        summary = {
            "mode": "dry-run",
            "report_file": str(target),
            "plan_hash": plan["plan_hash"],
            "companies": len(plan["companies"]),
            "divergences": len(plan["divergences"]),
            "leads_without_company": len(plan["leads_without_company"]),
            "touches": plan["touches"],
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return

    if not confirm_report:
        raise ValueError("--confirm-report is required with --apply")
    report_path = Path(confirm_report)
    if not report_path.is_file():
        raise ValueError(f"confirmed report not found: {confirm_report}")
    reviewed = json.loads(report_path.read_text())
    if reviewed.get("mode") != "dry-run":
        raise ValueError("--confirm-report must point to a dry-run report")
    async with AsyncSessionLocal() as session:
        current_plan = await load_phase3_plan(session)
    reviewed_hash = reviewed.get("plan_hash")
    if not reviewed_hash or reviewed_hash != current_plan["plan_hash"]:
        raise ValueError(
            "confirmed report is stale or does not match the current data; "
            "run --dry-run --report-file again and review it"
        )
    await ensure_phase3_schema(engine)
    async with AsyncSessionLocal() as session:
        result = await apply_phase3_plan(session, current_plan)
    print(json.dumps(result, indent=2, ensure_ascii=False))


async def _run_linkedin_backfill(
    dry_run: bool, report_file: str | None, confirm_report: str | None
) -> None:
    from apps.api.services.linkedin_backfill import (
        apply_linkedin_backfill_plan,
        load_linkedin_backfill_plan,
        report_for_dry_run,
    )

    if dry_run:
        if not report_file:
            raise ValueError("--report-file is required with --dry-run")
        async with AsyncSessionLocal() as session:
            plan = await load_linkedin_backfill_plan(session)
        report = report_for_dry_run(plan)
        target = Path(report_file)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(
            json.dumps(
                {
                    "mode": "dry-run",
                    "report_file": str(target),
                    "plan_hash": plan["plan_hash"],
                    "summary": plan["summary"],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return

    if not confirm_report:
        raise ValueError("--confirm-report is required with --apply")
    report_path = Path(confirm_report)
    if not report_path.is_file():
        raise ValueError(f"confirmed report not found: {confirm_report}")
    reviewed = json.loads(report_path.read_text())
    if reviewed.get("mode") != "dry-run":
        raise ValueError("--confirm-report must point to a dry-run report")
    async with AsyncSessionLocal() as session:
        current_plan = await load_linkedin_backfill_plan(session)
    reviewed_hash = reviewed.get("plan_hash")
    if not reviewed_hash or reviewed_hash != current_plan["plan_hash"]:
        raise ValueError(
            "confirmed report is stale or does not match the current data; "
            "run --dry-run --report-file again and review it"
        )
    async with AsyncSessionLocal() as session:
        result = await apply_linkedin_backfill_plan(session, current_plan)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="antleads-admin")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser(
        "create-admin", help="create an admin user with an interactive password prompt"
    )
    create.add_argument("--username", required=True)
    migrate = sub.add_parser(
        "migrate-companies",
        help="group leads into companies (use --dry-run first; --apply writes to the database)",
    )
    mode = migrate.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    phase3 = sub.add_parser(
        "migrate-phase3",
        help="migrate company negotiation fields, mirrors and touch links (requires confirmed report)",
    )
    phase3_mode = phase3.add_mutually_exclusive_group(required=True)
    phase3_mode.add_argument("--dry-run", action="store_true")
    phase3_mode.add_argument("--apply", action="store_true")
    phase3.add_argument("--report-file")
    phase3.add_argument("--confirm-report")
    linkedin_backfill = sub.add_parser(
        "linkedin-backfill-leads",
        help="create/link leads for eligible synced LinkedIn conversations (requires confirmed report)",
    )
    backfill_mode = linkedin_backfill.add_mutually_exclusive_group(required=True)
    backfill_mode.add_argument("--dry-run", action="store_true")
    backfill_mode.add_argument("--apply", action="store_true")
    linkedin_backfill.add_argument("--report-file")
    linkedin_backfill.add_argument("--confirm-report")
    args = parser.parse_args(argv)
    if args.command == "create-admin":
        try:
            asyncio.run(_run_create_admin(args.username))
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    elif args.command == "migrate-companies":
        try:
            asyncio.run(_run_migrate_companies(apply=bool(args.apply)))
        except (ValueError, RuntimeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    elif args.command == "migrate-phase3":
        try:
            asyncio.run(
                _run_migrate_phase3(
                    dry_run=bool(args.dry_run),
                    report_file=args.report_file,
                    confirm_report=args.confirm_report,
                )
            )
        except (ValueError, RuntimeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    elif args.command == "linkedin-backfill-leads":
        try:
            asyncio.run(
                _run_linkedin_backfill(
                    dry_run=bool(args.dry_run),
                    report_file=args.report_file,
                    confirm_report=args.confirm_report,
                )
            )
        except (ValueError, RuntimeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
