"""Train the interviewer model (chat + question writing): QLoRA on Qwen2.5-1.5B-Instruct.

    finetune/.venv/Scripts/python -m finetune.train_chat

Then export to Ollama (GGUF Q4_K_M) and register the baseline too:
    finetune/.venv/Scripts/python -m finetune.export_ollama --adapter finetune/out/chat-1.5b/adapter \
        --name interview-chat --base qwen2.5-1.5b --temperature 0.6
    finetune/.venv/Scripts/python -m finetune.export_ollama --base-only --name interview-chat-base \
        --base qwen2.5-1.5b --temperature 0.6
"""
from __future__ import annotations

import sys

from finetune.train import main as train

DEFAULTS = ["--task", "chat", "--base", "qwen2.5-1.5b", "--data", "finetune/data/chat", "--out", "finetune/out/chat-1.5b",
            "--max-seq-length", "2048", "--epochs", "2"]

if __name__ == "__main__":
    raise SystemExit(train(DEFAULTS + sys.argv[1:]))
