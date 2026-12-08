#!/usr/bin/env bash
# Stop what scripts/start.sh started.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_python.sh"
PY="$(venv_python)"
exec "$PY" "$ROOT/scripts/manage.py" stop "$@"
