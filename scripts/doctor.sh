#!/usr/bin/env bash
# Check Python, Node, Ollama and its models, the database, ports, and give fixes.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_python.sh"
PY="$(venv_python)"
exec "$PY" "$ROOT/scripts/manage.py" doctor "$@"
