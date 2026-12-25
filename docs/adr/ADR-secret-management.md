# ADR: Secret management for AntLeads production

## Status

Accepted and deployed to the single production VPS on 2026-12-21 (`feat/authentication`, commit
`00787f9`). Production compose now uses Compose secrets mounted from `/run/antleads/secrets` into
`/run/secrets` (root:root `0400`), with no plaintext secret variables in container environments.
The old compose backup containing plaintext secrets was removed after verification; pre-migration
MCP keys were revoked and the existing admin must change the password on next login.

### Phase 4 production closure (2026-12-22)

The company-centric Phase 4 roll out completed on 2026-12-22. Production runs the immutable image
`antleads@sha256:e7ca7a15246280dfb9c6dfe341fb8b80f2d6c5e344664a547a4711111d444841`
(code commit `20c47ed`), with the production compose pinned to that digest (commit `de535af`) and
secrets mounted from `/run/antleads/secrets` into `/run/secrets` (`0400 root:root`). Phase 2/3
migrations produced 5 companies, 9 contacts and 13 touches (Tirolez 5/11, Lindoya Verão 1/1), with
`lead_interactions_backup_p3` preserved for retention. `SESSION_SECRET_KEY` and internal
`MCP_API_KEY` were rotated in SOPS (commit `9aecd47`), old sessions and the previous individual MCP
key were invalidated, and `rayol` has `must_change_password=true`. Rollback artifacts and migration
report remain restricted until the approved 7-day retention period ends (2026-12-29).

## Context

The production stack runs on a single VPS (`srv2052080`, user `deploy`, SSH alias `vps-kuma`)
under `/srv/docker/antleads-test` with Docker Compose and Traefik. Discovery on 2026-12-21 found:

- `docker-compose.yml` is untracked in Git and has mode `0644` owned by `deploy:deploy`.
- Services: `antleads-test` (FastAPI/React, port 8000, volume `./data:/data`), `antleads-mcp-test`
  (same image, command `uv run --no-dev python -m apps.mcp.server`, port 8001 behind Traefik `/mcp`).
- Containers currently run as root (`Config.User` empty).
- Secrets in `environment:` before this migration: `SESSION_SECRET_KEY`, `INITIAL_PASSWORD`,
  `MCP_API_KEY` on `antleads`; `ANTLEADS_API_KEY` (copy of `MCP_API_KEY`) on `antleads-mcp`.
  `INITIAL_USERNAME` is configuration, not a secret. Old `MCP_ACCESS_TOKEN` and `MCP_DEFAULT_OWNER`
  were already removed with the individual MCP key migration.
- Secret scan: no real secret patterns found in tracked Git history. The untracked
  `docker-compose.yml` had two long API-key-like values (lines 21 and 50 at discovery time; values
  intentionally not reproduced). Those values are treated as compromised.
- Admin bootstrap was `seed_initial_user()` using `INITIAL_USERNAME`/`INITIAL_PASSWORD` on startup.
- MCP authenticates with individual `adk_...` keys verified by the backend; keys are hashed at rest
  with expiry, revocation, rate limit, `kid` (key id), scopes and usage log.
- There is no sops/age/gitleaks installed on the VPS or the operator Mac at discovery time. There is
  no CI pipeline; deploy was manual archive copy + `docker compose up -d --build`.
- Process user in containers is root, so secret files owned by root with mode `0400` are readable by
  both services; mounting the MCP API key into both containers is currently required because the
  MCP server calls the backend API with `MCP_API_KEY`.

## Decisions

1. **SOURCE OF TRUTH**: SOPS + age, encrypted file `secrets/prod.enc.yaml`, rule in `.sops.yaml`.
   Infisical is not used (would require explicit `MODO=infisical`).
2. **DELIVERY**: local operator workstation decrypts with the age identity (never stored on the VPS)
   using `scripts/deploy.sh`, uploads files over SSH stdin into `/run/antleads/secrets` (tmpfs),
   owner root, mode `0400`; Compose injects them into `/run/secrets/*` read-only. Secrets are never
   placed in `environment:`, `.env`, image layers, build args, argv or logs.
3. **APP CONFIG**: `apps/api/config.py` loads secrets from `*_FILE` first. In production
   (`APP_ENV=production`) direct environment secrets are rejected and missing/empty/short secrets fail
   startup closed. Diagnostics mention field/file names only, never values.
   Supported: `SESSION_SECRET_KEY_FILE`, `SESSION_SECRET_KEY_PREVIOUS_FILE`,
   `MCP_API_KEY_FILE`, `ANTLEADS_API_KEY_FILE` (MCP client).
4. **SESSION ROTATION**: `DualKeySessionMiddleware` signs new cookies with the current key and accepts
   cookies signed by the previous key until `SESSION_SECRET_KEY_PREVIOUS_EXPIRES_AT`; cookies loaded
   with the previous key are re-signed with the current key.
5. **BOOTSTRAP**: `INITIAL_PASSWORD`/`INITIAL_USERNAME` seeding removed. Admin is created with
   `python -m apps.api.cli create-admin --username <name>` (interactive `getpass`, no password in
   argv/env). New/reset users have `must_change_password=true`; login forces change before app use.
6. **MCP CREDENTIALS**: static token removed; individual keys only, hashed SHA-256, `kid` = key UUID,
   expiry, revocation, per-key rate limit, scopes (`leads:read`, `leads:write`) enforced by the MCP
   server, and `mcp_key_usage` audit rows on verify.
7. **ROTATION**: all previous values are considered compromised; planned rotation is dual-key for
   sessions, revoke old MCP/API key and existing individual keys as needed, force admin password
   change. Production rotation is gated on explicit human confirmation.
8. **OUT OF SCOPE FOR THIS MIGRATION**: secrets manager beyond SOPS+age, OAuth 2.1, non-root container
   migration, general API rate limiting, cookie CSRF/audit hardening, automated backups, CI pipeline.

## Consequences

- Positive: no secret in `docker inspect`, `printenv`, compose/env files; deploys fail closed; clear
  rotation path; MCP keys are individually revocable and scoped.
- Costs/risks: deploy now requires the operator age key and SSH `sudo` to write `/run/antleads/secrets`;
  containers run as root; `/run` is tmpfs so after VPS reboot `docker compose up` would fail until the
  deploy script re-injects secrets (or systemd/startup job runs it); the team must securely store and
  back up the age identity outside the VPS; SOPS binary is an operator dependency.
- Follow-up technical debt remains: plain secrets may still exist in chat/terminal history from the
  earlier period and must be rotated; no automated backup; no general login/API rate limit; cookie
  hardening beyond dual-key.

## Open questions / blockers

1. Where is the team's age identity stored, and what is the age public recipient to put in `.sops.yaml`?
2. Who runs the deploy/rotation window and confirms production cutover?
3. Keep containers as root for now (files `0400 root`) or approve a follow-up non-root UID migration
   with `chown` of `/data`?
4. Should the existing admin `rayol` be forced to change password on next login immediately after
   this migration is deployed? (Current code marks admins `must_change_password=1` when the migration
   first adds the column.)
