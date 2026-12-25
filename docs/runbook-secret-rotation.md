# Runbook: AntLeads secret management and rotation

## Prerequisites

- `sops` and `age` installed on the **operator workstation** (not required on the VPS).
- Age identity stored outside the VPS (password manager with 2FA + offline backup). Reference it with
  `export SOPS_AGE_KEY_FILE=/path/to/age-keys.txt`.
- SSH access to VPS (default alias `vps-kuma`, deploy dir `/srv/docker/antleads-test`).
- Never paste secret values in chat, tickets, shell history or Git.

## Initial setup (one-time)

1. Generate/obtain team age keypair on the operator machine:
   `age-keygen -o key.txt`; store `key.txt` in the password manager/offline backup; put only the
   `age1...` public recipient in `.sops.yaml`.
2. Create real secret values locally and encrypt them with SOPS (do not overwrite the real
   `secrets/prod.enc.yaml` with placeholders; JSON/YAML values are 64-char hex):
   ```bash
   export SOPS_AGE_KEY_FILE="$HOME/.config/sops/age/keys.txt"
   cat > secrets/prod.yaml <<'YAML'
   SESSION_SECRET_KEY: "<new random value>"
   MCP_API_KEY: "<another random value>"
   YAML
   sops --encrypt secrets/prod.yaml > secrets/prod.enc.yaml
   rm -f secrets/prod.yaml   # or edit encrypted file with: sops secrets/prod.enc.yaml
   ```
   Never commit `secrets/prod.yaml`; it is ignored by `.gitignore`.
   Values: `SESSION_SECRET_KEY` (>=32 random bytes, e.g. `openssl rand -hex 32`),
   `MCP_API_KEY` (>=32 random bytes), optional `SESSION_SECRET_KEY_PREVIOUS` during rotation only.
   Do **not** set `SESSION_SECRET_KEY_PREVIOUS` on the first cutover from the compromised key.
3. Update VPS compose to use file-based env (`_FILE`) and Compose secrets/bind mounts (see
   `docker-compose.example.yml`; production release template in
   `docker-compose.production.yml`, with images pinned to the release digest, no `build:`,
   and `APP_ENV=production`) and remove all secret values from
   `environment:`. Deploy uses `docker compose up -d --force-recreate --no-build` and fails
   unless both containers run the exact release image digest. Immediately restrict the current
   production compose with
   `chmod 600 /srv/docker/antleads-test/docker-compose.yml` (owner `deploy`/root), even before any
   backup. If an old compose still contains plaintext secrets, its backup must be encrypted with
   SOPS/age or held only as a restricted encrypted artifact; never leave a plaintext `.bak` or
   alternate compose in `/srv/docker/antleads-test`. Temporary plaintext for editing may exist only
   in root-only tmpfs (`0700`), removed/shredded immediately. Confirm before opening traffic that no
   plaintext `.bak`/`.env` copy remains in the directory.
4. Before building a release image, confirm `.dockerignore` excludes `secrets/`, `.sops.yaml`,
   `*.agekey`, `keys.txt`, `*.db`, `*.sqlite*`, `*.bak`, `*.dump`, `*.tar`, `*.tar.gz`,
   `phase3-report*.json`, `migration-report*.json`, reports/backups and `.env*`. `Dockerfile` uses
   `COPY . .`, so build from the fixed release commit, record the commit SHA and image digest, and
   validate the exported image (`docker save ... | tar -tf -`, secret scan and
   `docker image inspect`) for no secrets/config files or secret env values in layers/config.
5. Deploy with `SOPS_AGE_KEY_FILE="$HOME/.config/sops/age/keys.txt" ENV_NAME=prod scripts/deploy.sh`
   (run from this repo on the operator workstation). The script decrypts locally, injects root-owned
   `0400` files into `/run/antleads/secrets` on the VPS via a one-shot Docker helper (no
   interactive sudo needed), removes any stale previous-key file, restricts and validates compose,
   rebuilds/recreates with `--force-recreate`, and fails if secret names appear in
   `docker inspect`/`printenv`.
6. Verify without printing secret values:
   ```bash
   docker inspect antleads-test --format '{{range .Config.Env}}{{println .}}{{end}}' | awk -F= '/^(SESSION_SECRET_KEY|MCP_API_KEY|INITIAL_PASSWORD)=/{found=1} END{exit found}'
   # expected: exit 0 (no plaintext secret env names)
   docker exec antleads-test sh -c 'for v in SESSION_SECRET_KEY MCP_API_KEY INITIAL_PASSWORD; do test -z "$(printenv "$v")" || exit 1; done'
   docker exec antleads-test stat -c '%a %U:%G %n' /run/secrets/session_secret_key /run/secrets/mcp_api_key
   # expected: 400 root:root /run/secrets/...
   curl -fsS https://lead.uplay.com.br/health
   curl -sS -o /dev/null -w '%{http_code}\n' https://lead.uplay.com.br/api/v1/companies
   # expected: 401 without a session/API key
   ```
7. Rotate/invalidate old credentials: revoke old MCP keys in **Configuration → MCP**, generate new
   keys for Claude/Gemini with minimum scope and expiry, update client headers, verify old tokens
   return 401; force admin password change (see below) and change `rayol` password from the
   temporary one. The 2026-12-21 cutover revoked all pre-migration active MCP keys, so generate new
   keys after logging in with the forced password change.

> Note: `/run` is tmpfs. After a VPS reboot the secret directory is gone and `docker compose up`
> will fail closed until `scripts/deploy.sh` is run again from the operator workstation.

## Rotate `SESSION_SECRET_KEY` with dual-key (no logout)

1. Move current key value to `SESSION_SECRET_KEY_PREVIOUS` in the encrypted YAML, set a new
   `SESSION_SECRET_KEY`, set `SESSION_SECRET_KEY_PREVIOUS_EXPIRES_AT` (ISO UTC, e.g. +24h).
2. On VPS compose, add the previous secret file mount and env
   `SESSION_SECRET_KEY_PREVIOUS_FILE=/run/secrets/session_secret_key_previous` +
   `SESSION_SECRET_KEY_PREVIOUS_EXPIRES_AT=<same value>`.
3. Run `ENV_NAME=prod scripts/deploy.sh`. Existing sessions continue to validate with the previous
   key and are re-signed with the new key on use.
4. After the expiry window, remove `SESSION_SECRET_KEY_PREVIOUS*` from encrypted YAML, compose and
   re-deploy. Confirm old-key cookies are rejected.

## Rotate `MCP_API_KEY` (backend ↔ MCP service)

1. Generate new value locally, update `MCP_API_KEY` in encrypted YAML, run deploy script. Both
   `antleads` and `antleads-mcp` read the same mounted file; old key stops working after restart.
2. Revoke/rotate user-facing MCP API keys in **Configuration → MCP** as needed.

## Bootstrap admin / forgotten password

- No default password exists. Create a new admin from the VPS:
  ```bash
  docker compose -f /srv/docker/antleads-test/docker-compose.yml run --rm antleads \
    uv run --no-dev python -m apps.api.cli create-admin --username <name>
  ```
  The CLI prompts for the password interactively; the user must change it on first login.
- Existing admin `rayol` is forced to change password by `must_change_password` after this migration.

## Urgent incident (secret leaked)

1. Assume compromise: rotate `SESSION_SECRET_KEY` with dual-key (or invalidate all sessions by
   removing `SESSION_SECRET_KEY_PREVIOUS`), rotate `MCP_API_KEY`, revoke all MCP keys in the UI,
   change admin passwords; check `docker logs`/`mcp_key_usage` for abuse.
2. Remove any leaked value from non-encrypted files/history if present; re-encrypt SOPS file.
3. Redeploy via script and verify acceptance checks above.

## Lost age key recovery

- If the age identity is lost and there is no offline backup, SOPS cannot decrypt `prod.enc.yaml`.
  Recovery requires a new keypair/recipient, generating new production secret values, updating
  compose/secrets via `sops`, and redeploying (all sessions/MCP API keys invalidated). Keep the age
  identity backed up out-of-band; it must never live on the VPS or in the same backup as the compose.

## Phase 4 rollout / company migration checklist

- Keep the production database backup, old image and encrypted/restricted compose backup outside
  Git, with checksums and a tested restore, until the approved retention period ends.
- Run `migrate-companies --dry-run`/`--apply`, then `migrate-phase3 --dry-run --report-file ...`.
  The Tirolez divergences (`stage`, `estimated_value`, `next_action_date`) require explicit human
  confirmation before `migrate-phase3 --apply --confirm-report ...`; a stale report hash must fail.
- Retain `lead_interactions_backup_p3`, the Phase 3 report, backups and old image artifacts until the
  approved retention period ends; remove only after explicit approval and a fresh backup.
- Rollback to the old image must inject legacy env secrets only into restricted tmpfs/process
  environment, prefer rotated values, never persist plaintext compose/env copies, and rotate any
  exposed secret afterwards.
- Counts in `/funnel` and `/leads/stats/overview` are per active contact; company value is counted
  once per active company. Export CSV/JSON rows remain per contact, while preview/JSON totals are
  deduplicated per company. Companies with `archived_at` are excluded from active metrics.


## Phase 4 production closure — 2026-12-22

- Status: maintenance window concluded; production healthy on `antleads@sha256:e7ca7a15246280dfb9c6dfe341fb8b80f2d6c5e344664a547a4711111d444841` (`20c47ed`); compose pinned in `de535af`; secret rotation in `9aecd47`.
- Phase 2/3 chain applied after encrypted compose backup, encrypted/checked `.bak` removal, stopped-container DB backup and restore test; fresh Phase 3 report (`plan_hash` `08d28cc3bc1a44ae3d67747f58ea7f919b6404638b3dbdd249362df2272965ce`) was human-confirmed before apply.
- Verified counts: 5 companies, 9 contacts, 13 touches; Tirolez 5 contacts/11 touches (`qualified`, `0.0`, `2026-12-23`), Lindoya Verão 1/1; all touches have `company_id`; legacy authors `NULL`; `lead_interactions_backup_p3=13`; integrity/FKs/indexes/constraint OK; Teste Claude preserved.
- Verified security: both containers on release digest, no plaintext secrets in `inspect`/`printenv`/compose, `/run/secrets` `0400 root:root`, old backend key returns 401, old session cookie returns 401, old individual MCP key revoked, new individual key active with `leads:read,leads:write` and 90-day expiry, `rayol` forced to change password.
- Backups/report/rollback artifacts retained in restricted storage through **2026-12-29**; do not delete before that date or without fresh explicit confirmation and a new backup.

### Post-go-live checklist (owners/deadlines to confirm)

| Item | Suggested owner | Deadline |
| --- | --- | --- |
| Consume temporary `rayol` password, complete forced change, delete local temp file; copy new MCP token to password manager/client and delete local temp file (never paste secrets in chat/ticket) | rayol / operador | 2026-12-23 |
| Confirm Claude/Gemini client uses new key prefix `adk_3l8PLdJm...`; old key is revoked | rayol / client owner | 2026-12-23 |
| Monitor health/logs/login/MCP/UI and metrics for 24–72h | operador AntLeads | 2026-12-25 |
| Retention review: fresh backup, then DROP `lead_interactions_backup_p3` (optional low-traffic VACUUM), remove migration report, pre/post DB backups, encrypted old compose and old image artifacts only after explicit confirmation | operador | after 2026-12-29 |
| Bulk import readiness: extend template (LinkedIn, aniversário, site, próxima mensagem, próximo toque, decision_role), aggregate/normalize multi-contact companies, test sample with valid owner and JSON history, enforce 10 MB/5,000 rows and import rate limit | produto/importação | before next bulk load |
| Decide fate of preserved “Teste Claude” record | produto | after observation window |
| Residual hardening: non-root containers, timezone/DTZ warnings, documented per-contact tasks/import/export limits | engenharia | next planning cycle |
