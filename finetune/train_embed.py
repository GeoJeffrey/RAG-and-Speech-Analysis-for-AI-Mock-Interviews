"""Fine-tune the embedding model for resume-evidence search.

    finetune/.venv/Scripts/python -m finetune.train_embed

Base: sentence-transformers/all-MiniLM-L6-v2, the model behind the app's
current `ollama/all-minilm` (384 dimensions, so the database vector column and
stored chunk size do not change). Loss: MultipleNegativesRankingLoss on
(query, matching resume line, hard negative from the same resume) triples from
finetune/data/embed/train.jsonl; the other lines in the batch act as extra
negatives. Writes finetune/out/embed-minilm/ (a sentence-transformers model)
and train_report.json (pairs, time, final loss, peak GPU memory).
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

if os.getenv("FT_CACHE_DIR"):   # optional: keep model downloads off a full system drive
    os.environ.setdefault("HF_HOME", os.path.join(os.environ["FT_CACHE_DIR"], "hf"))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

ROOT = Path(__file__).resolve().parents[1]
BASE = "sentence-transformers/all-MiniLM-L6-v2"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--data", type=Path, default=ROOT / "finetune" / "data" / "embed" / "train.jsonl")
    ap.add_argument("--out", type=Path, default=ROOT / "finetune" / "out" / "embed-minilm")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-5)
    args = ap.parse_args(argv)

    import torch
    from datasets import Dataset
    from sentence_transformers import (SentenceTransformer, SentenceTransformerTrainer,
                                       SentenceTransformerTrainingArguments, losses)
    from sentence_transformers.training_args import BatchSamplers

    rows = [json.loads(l) for l in args.data.read_text(encoding="utf-8").splitlines() if l.strip()]
    data = Dataset.from_dict({"anchor": [r["query"] for r in rows], "positive": [r["positive"] for r in rows],
                              "negative": [r["negative"] for r in rows]})
    model = SentenceTransformer(args.base)
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    started = time.perf_counter()
    trainer = SentenceTransformerTrainer(
        model=model, train_dataset=data, loss=losses.MultipleNegativesRankingLoss(model),
        args=SentenceTransformerTrainingArguments(
            output_dir=str(args.out / "checkpoints"), num_train_epochs=args.epochs,
            per_device_train_batch_size=args.batch_size, learning_rate=args.lr, warmup_ratio=0.1,
            batch_sampler=BatchSamplers.NO_DUPLICATES, logging_steps=10, save_strategy="no", seed=13,
            report_to="none", fp16=torch.cuda.is_available()))
    result = trainer.train()
    seconds = time.perf_counter() - started
    model.save(str(args.out))
    report = {"base": args.base, "pairs": len(rows), "epochs": args.epochs, "batch_size": args.batch_size,
              "steps": result.global_step, "train_loss": round(result.training_loss, 4), "train_seconds": round(seconds),
              "dimensions": model.get_sentence_embedding_dimension(),
              "peak_gpu_memory_gb": round(torch.cuda.max_memory_reserved() / 2**30, 2) if torch.cuda.is_available() else None}
    (args.out / "train_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
