#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
AGENT_ROOT="$SCRIPT_DIR"
VENV_DIR="$AGENT_ROOT/.venv"
ACTIVATE_SCRIPT="$VENV_DIR/bin/activate"
ROOT_ENV_FILE="$PROJECT_ROOT/.env"

# Disable SDK tracing so the run never attempts to export telemetry (requires extra API scopes).
export OPENAI_AGENTS_DISABLE_TRACING=1

if [[ ! -f "$ACTIVATE_SCRIPT" ]]; then
  cat >&2 <<'MSG'
[agent-system] Virtual environment not found.
Please create it with:
  cd agent-system
  python -m venv .venv
  source .venv/bin/activate
  pip install -r requirements.txt
MSG
  exit 1
fi

# Load repo-level .env so OPENAI credentials/CA bundle are always exported for Codex + orchestrator.
if [[ -f "$ROOT_ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ROOT_ENV_FILE"
  set +a
else
  echo "[agent-system] WARNING: $ROOT_ENV_FILE not found; OPENAI_* env vars must be supplied manually." >&2
fi

# shellcheck disable=SC1090
source "$ACTIVATE_SCRIPT"

# Verify certifi bundle exists inside the venv; install Arm root helper if missing.
CERTIFI_PEM="$("$VENV_DIR/bin/python" - <<'PY'
import certifi
print(certifi.where())
PY
)"

if [[ ! -f "$CERTIFI_PEM" ]]; then
  echo "[agent-system] certifi bundle not found in venv; installing Arm root CA..." >&2
  if ! curl -sSfL https://artifactory.arm.com/artifactory/vault.pki/ent-pki/helpers/python/certifi-install-root.sh | sh; then
    echo "[agent-system] ERROR: Failed to install certifi root bundle; aborting." >&2
    exit 1
  fi
fi

: "${AGENT_SYSTEM_VERBOSE_LOGGING:=1}"
export AGENT_SYSTEM_VERBOSE_LOGGING

cd "$PROJECT_ROOT"
exec python agent-system/codex_mcp.py "$@"
