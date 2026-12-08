#!/bin/sh
# Start the API on a hosted deployment (render.yaml, docs/DEPLOY.md):
# migrations, the demo account when DEMO_EMAIL is set, then the server on $PORT.
set -e
alembic upgrade head
if [ -n "${DEMO_EMAIL:-}" ]; then
  if [ "${DEMO_RESET_ON_START:-0}" = "1" ]; then python seed_demo.py --reset; else python seed_demo.py; fi
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
