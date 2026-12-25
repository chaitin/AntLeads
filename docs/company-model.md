# Company-owned negotiation model (Phase 3)

Phase 3 moves negotiation state from individual leads to persisted companies while
keeping legacy lead routes and MCP tools working.

## Canonical fields and mirror

- `companies` owns `name`, `normalized_name`, `sector`, `city`, `site`, `stage`,
  `owner`, `estimated_value`, `next_action_date`, `next_message`, `next_touch_date`
  and `archived_at`.
- `leads` (contacts) keep `company_id`, `decision_role` (`decision_maker`,
  `influencer`, `user`, `other`) and legacy negotiation columns
  (`stage`, `owner`, `estimated_value`, `next_action_date`, `next_message`) as a
  mirror of the company for linked contacts.
- All writes go through `apps/api/services/company_service.py`:
  `PATCH /api/v1/companies/{id}`, `PATCH /api/v1/leads/{id}` and MCP
  `update_lead` delegate negotiation fields to the company and synchronize the
  mirror in the same transaction.
- All lead creation paths (`POST /api/v1/leads`, `/leads/import`,
  `/data/import/commit`, widget submissions and MCP `create_lead`) use the same
  normalized-name helper to find or create the company and link the contact.
- Contacts without a company remain `company_id = NULL` with their own legacy
  fields; no synthetic "Sem empresa" company is created.

## Company changes and deletion

- Changing `contact_info.company` on a linked lead re-links it through the same
  helper (creating a new company only when needed). Existing touches keep the
  original `company_id`; new touches use the contact's current company.
- Deleting a contact deletes its own interactions via the existing cascade; the
  company and any company-level touches (`lead_id = NULL`) remain. No company is
  automatically deleted.
- `archived_at` is a separate flag, not a funnel stage. Archived companies are
  excluded from active funnel, lead stats and export value totals.

## Touches

`lead_interactions` was evolved in place, preserving IDs, counts, FKs, indexes and
cascade. A transactional rebuild creates an audit backup
(`lead_interactions_backup_p3`), verifies row counts and foreign keys, makes
`lead_id` nullable, adds nullable `company_id`/`author`, adds the
`(company_id, date)` index and the `company_id IS NOT NULL OR lead_id IS NOT NULL`
check constraint. Migration backfills `company_id` from each lead; old authors remain
`NULL`. API responses expose `contact_id` as an alias for `lead_id`.

## Metrics

`GET /api/v1/funnel`, `GET /api/v1/leads/stats/overview`, export preview total and
export JSON `total_value` count each active company's `estimated_value` once per
company plus unlinked lead values. Per-contact lead counts and rows remain per lead.

## Migration CLI (copy/test first)

Run Phase 2 grouping before Phase 3. Phase 3 requires the report produced by
dry-run to be reviewed and passed back to apply; a stale report is rejected.

```bash
python -m apps.api.cli migrate-companies --dry-run
python -m apps.api.cli migrate-companies --apply

python -m apps.api.cli migrate-phase3 --dry-run --report-file /tmp/phase3-report.json
# review divergences and touched/backfilled counts
python -m apps.api.cli migrate-phase3 --apply --confirm-report /tmp/phase3-report.json
```

Dry-run writes a persistent JSON report containing proposed company values,
contact divergences, touches to backfill and a stable `plan_hash`. Apply verifies
that the confirmed report hash matches the current data before changing schema or
rows. The script has no Tirolez/Natan exception; Tirolez is kept as a normal company
with all five contacts.

## Phase 3 limitations

Tasks, bulk CSV/JSON import validation and export row layouts remain per lead.
Data import commits still create/update lead rows but company negotiation values are
synchronized through the helper on commit. Archived companies remain present in
company read/list endpoints and are only excluded from active metrics/totals.
