#!/usr/bin/env bash
# Install everything and prepare the app (safe to run again).
#   scripts/setup.sh [--profile auto|cpu|gpu6|api] [--skip-models] [--skip-web]
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_python.sh"
PY="$(venv_python --create)"
exec "$PY" "$ROOT/scripts/manage.py" setup "$@"
