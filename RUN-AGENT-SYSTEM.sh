#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
AGENT_ROOT="$SCRIPT_DIR"
VENV_DIR="$AGENT_ROOT/.venv"
ACTIVATE_SCRIPT="$VENV_DIR/bin/activate"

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

# shellcheck disable=SC1090
source "$ACTIVATE_SCRIPT"

: "${AGENT_SYSTEM_VERBOSE_LOGGING:=1}"
export AGENT_SYSTEM_VERBOSE_LOGGING

cd "$PROJECT_ROOT"
exec python agent-system/codex_mcp.py "$@"
