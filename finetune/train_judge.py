"""Train the answer judge: QLoRA on Qwen2.5-3B-Instruct with the judge data.

    finetune/.venv/Scripts/python -m finetune.train_judge            # full run
    finetune/.venv/Scripts/python -m finetune.train_judge --base qwen3-4b --out finetune/out/judge-qwen3-4b

Then export to Ollama:  finetune/.venv/Scripts/python -m finetune.export_ollama --adapter finetune/out/judge-3b/adapter --name interview-judge
"""
from __future__ import annotations

import sys

from finetune.train import main as train

DEFAULTS = ["--task", "judge", "--base", "qwen2.5-3b", "--data", "finetune/data/judge", "--out", "finetune/out/judge-3b",
            "--max-seq-length", "4096"]

if __name__ == "__main__":
    # Later flags win, so anything given on the command line overrides the defaults.
    raise SystemExit(train(DEFAULTS + sys.argv[1:]))
