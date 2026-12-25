#!/usr/bin/env bash
# Deploy uPlay Leads with secrets decrypted from SOPS on the operator workstation
# and injected over SSH into a RAM-backed directory on the VPS (/run/antleads/secrets).
# Requirements: sops, age identity available locally (SOPS_AGE_KEY_FILE), ssh + docker access.
set -euo pipefail

ENV_NAME="${ENV_NAME:-prod}"
REMOTE_HOST="${REMOTE_HOST:-vps-kuma}"
REMOTE_DIR="${REMOTE_DIR:-/srv/docker/antleads-test}"
SECRETS_DIR_REMOTE="${SECRETS_DIR_REMOTE:-/run/antleads/secrets}"
ENC_FILE="secrets/${ENV_NAME}.enc.yaml"
AGE_KEY="${SOPS_AGE_KEY_FILE:-$HOME/.config/sops/age/keys.txt}"
# Immutable image ID/digest of the release being deployed. Override only for a new release.
RELEASE_IMAGE_DIGEST="${RELEASE_IMAGE_DIGEST:-sha256:77baad549ba8d813a8ca2f496ae208d5a9c40fe52420d79f580a025528398749}"
COMPOSE_CONTAINERS=("antleads-test" "antleads-mcp-test")

fail() { echo "deploy error: $*" >&2; exit 1; }

command -v sops >/dev/null 2>&1 || fail "sops is not installed on the operator machine"
command -v ssh >/dev/null 2>&1 || fail "ssh is not installed"
[ -f "$AGE_KEY" ] || fail "age identity not found at $AGE_KEY (set SOPS_AGE_KEY_FILE; keep it outside the VPS)"
[ -f "$ENC_FILE" ] || fail "encrypted secrets file not found: $ENC_FILE"
grep -q '^sops:' "$ENC_FILE" || fail "$ENC_FILE is not SOPS-encrypted; encrypt it with the team's age recipient first"

# sops on macOS does not always discover the default age key path; export it explicitly.
export SOPS_AGE_KEY_FILE="$AGE_KEY"

# Pick an existing local image on the VPS for a one-shot root helper container.
# This avoids requiring passwordless sudo: deploy is in the docker group, and the
# helper writes root-owned 0400 files into the host's tmpfs /run without secrets
# appearing in argv or logs (contents arrive over stdin only).
HELPER_IMAGE="${SECRETS_HELPER_IMAGE:-}"
if [ -z "$HELPER_IMAGE" ]; then
  for candidate in antleads:latest python:3.11-slim; do
    if ssh "$REMOTE_HOST" "docker image inspect '$candidate' >/dev/null 2>&1"; then
      HELPER_IMAGE="$candidate"
      break
    fi
  done
fi
[ -n "$HELPER_IMAGE" ] || fail "no helper Docker image found on $REMOTE_HOST (set SECRETS_HELPER_IMAGE)"

TMP_DIR="$(mktemp -d "${TMPDIR:-/dev/shm}/antleads-secrets.XXXXXX" 2>/dev/null || mktemp -d)"
cleanup() { rm -rf "$TMP_DIR"; }
trap cleanup EXIT INT TERM

extract_secret() {
  local key="$1" out="$2"
  if sops -d --extract "[\"$key\"]" "$ENC_FILE" >"$out" 2>/dev/null; then
    chmod 600 "$out"
    return 0
  fi
  rm -f "$out"
  return 1
}

extract_secret SESSION_SECRET_KEY "$TMP_DIR/session_secret_key" || fail "SESSION_SECRET_KEY missing from $ENC_FILE"
extract_secret MCP_API_KEY "$TMP_DIR/mcp_api_key" || fail "MCP_API_KEY missing from $ENC_FILE"
# Optional: only used for dual-key session rotation in future rotations.
extract_secret SESSION_SECRET_KEY_PREVIOUS "$TMP_DIR/session_secret_key_previous" || true

# Ensure the tmpfs secrets directory exists with root-only ownership/permissions.
ssh "$REMOTE_HOST" "docker run --rm --user 0:0 --entrypoint sh -v /run:/run '$HELPER_IMAGE' -c 'umask 077; mkdir -p \"$SECRETS_DIR_REMOTE\"; chown 0:0 \"$SECRETS_DIR_REMOTE\"; chmod 0700 \"$SECRETS_DIR_REMOTE\"'"

write_remote_secret() {
  local name="$1"
  ssh "$REMOTE_HOST" "docker run --rm -i --user 0:0 --entrypoint sh -v /run:/run '$HELPER_IMAGE' -c 'umask 077; cat > \"$SECRETS_DIR_REMOTE/$name\"; chown 0:0 \"$SECRETS_DIR_REMOTE/$name\"; chmod 0400 \"$SECRETS_DIR_REMOTE/$name\"'" <"$TMP_DIR/$name"
}

write_remote_secret session_secret_key
write_remote_secret mcp_api_key
if [ -f "$TMP_DIR/session_secret_key_previous" ]; then
  write_remote_secret session_secret_key_previous
else
  ssh "$REMOTE_HOST" "docker run --rm --user 0:0 --entrypoint sh -v /run:/run '$HELPER_IMAGE' -c 'rm -f \"$SECRETS_DIR_REMOTE/session_secret_key_previous\"'"
fi

# Keep the production compose file restricted even when it still contains legacy plaintext secrets.
ssh "$REMOTE_HOST" "chmod 600 '$REMOTE_DIR/docker-compose.yml'"

# Require the immutable release image locally and never build on the production host.
ssh "$REMOTE_HOST" "docker image inspect '$RELEASE_IMAGE_DIGEST' >/dev/null 2>&1" \
  || fail "release image $RELEASE_IMAGE_DIGEST is missing on $REMOTE_HOST"

# Validate compose and recreate containers from the pinned release image
# (the API caches settings in memory with lru_cache).
ssh "$REMOTE_HOST" "cd '$REMOTE_DIR' && docker compose config --quiet && docker compose up -d --force-recreate --no-build"

# Fail closed if either container is not running the exact release image ID/digest.
for container in "${COMPOSE_CONTAINERS[@]}"; do
  actual_image="$(ssh "$REMOTE_HOST" "docker inspect --format '{{.Image}}' '$container'")"
  [ "$actual_image" = "$RELEASE_IMAGE_DIGEST" ] \
    || fail "container $container is running image $actual_image, expected $RELEASE_IMAGE_DIGEST"
done

# Fail if a plaintext secret leaked back into container environment variables.
ssh "$REMOTE_HOST" "docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' antleads-test | awk -F= '/^(SESSION_SECRET_KEY|MCP_API_KEY|INITIAL_PASSWORD)=/{found=1} END{exit found}'" \
  || fail "plaintext secret found in antleads-test environment"
ssh "$REMOTE_HOST" "docker exec antleads-test sh -c 'for v in SESSION_SECRET_KEY MCP_API_KEY INITIAL_PASSWORD; do test -z \"\$(printenv \"\$v\")\" || exit 1; done'" \
  || fail "plaintext secret found in antleads-test printenv"

echo "Deploy finished. Secrets remain only in $SECRETS_DIR_REMOTE (tmpfs, root:root 0400)."
