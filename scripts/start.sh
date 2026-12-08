#!/usr/bin/env bash
# Start the API, the worker (with REDIS_URL) and the web app; prints the addresses.
#   scripts/start.sh [--api-port 8000] [--web-port 3000] [--no-web]
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_python.sh"
PY="$(venv_python)"
exec "$PY" "$ROOT/scripts/manage.py" start "$@"
