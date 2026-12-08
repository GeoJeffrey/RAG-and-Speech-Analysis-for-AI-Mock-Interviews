#!/usr/bin/env bash
# Optional: download the fine-tuned models from Hugging Face and register them in Ollama.
#   scripts/pull-finetuned.sh [--only interview-chat] [--repo someone/ai-mock-interview-models]
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/_python.sh"
PY="$(venv_python)"
cd "$ROOT" && exec "$PY" -m finetune.pull_hf "$@"
