"""QLoRA fine-tuning with Unsloth on a small GPU (6 GB).

    finetune/.venv/Scripts/python -m finetune.train --task judge \
        --base unsloth/Qwen2.5-3B-Instruct-bnb-4bit --data finetune/data/judge --out finetune/out/judge-3b

Reads {train,val}.jsonl of chats ({"messages": [system, user, assistant]}),
trains a LoRA adapter on a 4-bit base model with the loss on the assistant
reply only, and writes the adapter plus train_report.json (examples, steps,
time, losses, peak GPU memory). Runs without the API server or any API key.

Settings for 6 GB: 4-bit base, LoRA r=16 on all linear layers, batch size 1
with gradient accumulation 8, Unsloth gradient checkpointing, sequence length
4,096 (the longest judge prompt with a long answer is well under that).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if os.getenv("FT_CACHE_DIR"):   # optional: keep model downloads off a full system drive
    os.environ.setdefault("HF_HOME", os.path.join(os.environ["FT_CACHE_DIR"], "hf"))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")       # the xet download protocol hangs on this network; plain HTTPS works
os.environ.setdefault("UNSLOTH_RETURN_LOGITS", "0")

BASES = {
    "qwen2.5-3b": "unsloth/Qwen2.5-3B-Instruct-bnb-4bit",
    "qwen2.5-1.5b": "unsloth/Qwen2.5-1.5B-Instruct-bnb-4bit",
    "qwen3-4b": "unsloth/Qwen3-4B-Instruct-2507-bnb-4bit",
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", required=True, help="a label for the report, e.g. judge or chat")
    ap.add_argument("--base", default="qwen2.5-3b", help=f"one of {list(BASES)} or a Hugging Face id")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-seq-length", type=int, default=4096)
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--batch-size", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--max-steps", type=int, default=-1, help="stop early (smoke tests)")
    ap.add_argument("--limit", type=int, default=0, help="use only the first N training examples")
    args = ap.parse_args(argv)

    import torch
    from unsloth import FastLanguageModel   # import before transformers/trl, as Unsloth asks
    from unsloth.chat_templates import train_on_responses_only
    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    if not torch.cuda.is_available():
        raise SystemExit("No CUDA GPU found: training needs the NVIDIA GPU.")
    gold_guard(args.data)
    train_rows, val_rows = read_jsonl(args.data / "train.jsonl"), read_jsonl(args.data / "val.jsonl")
    if args.limit:
        train_rows = train_rows[:args.limit]
    base = BASES.get(args.base, args.base)
    print(f"{args.task}: {len(train_rows)} train / {len(val_rows)} validation examples, base {base}")

    started = time.perf_counter()
    torch.cuda.reset_peak_memory_stats()
    model, tokenizer = FastLanguageModel.from_pretrained(base, max_seq_length=args.max_seq_length,
                                                         load_in_4bit=True, dtype=None)
    model = FastLanguageModel.get_peft_model(
        model, r=args.rank, lora_alpha=args.rank, lora_dropout=0.0, bias="none",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        use_gradient_checkpointing="unsloth", random_state=13)
    loaded_s = time.perf_counter() - started

    def to_text(rows):
        texts = [tokenizer.apply_chat_template(r["messages"], tokenize=False) for r in rows]
        lengths = [len(tokenizer(t).input_ids) for t in texts]
        too_long = sum(n > args.max_seq_length for n in lengths)
        if too_long:
            print(f"warning: {too_long} examples longer than {args.max_seq_length} tokens are cut")
        return Dataset.from_dict({"text": texts}), lengths

    train_ds, train_lengths = to_text(train_rows)
    val_ds, _ = to_text(val_rows)
    trainer = SFTTrainer(
        model=model, tokenizer=tokenizer, train_dataset=train_ds, eval_dataset=val_ds,
        args=SFTConfig(
            output_dir=str(args.out / "checkpoints"), dataset_text_field="text", max_seq_length=args.max_seq_length,
            per_device_train_batch_size=args.batch_size, gradient_accumulation_steps=args.grad_accum,
            per_device_eval_batch_size=1, num_train_epochs=args.epochs, max_steps=args.max_steps,
            learning_rate=args.lr, lr_scheduler_type="cosine", warmup_steps=10, weight_decay=0.01,
            optim="adamw_8bit", logging_steps=5, eval_strategy="epoch" if args.max_steps < 0 else "no",
            save_strategy="no", bf16=torch.cuda.is_bf16_supported(), fp16=not torch.cuda.is_bf16_supported(),
            seed=13, report_to="none", dataset_num_proc=1, packing=False),
    )
    # Loss on the assistant's reply only (Qwen chat markers).
    trainer = train_on_responses_only(trainer, instruction_part="<|im_start|>user\n",
                                      response_part="<|im_start|>assistant\n")
    result = trainer.train()
    train_s = time.perf_counter() - started - loaded_s
    metrics = trainer.evaluate() if val_rows else {}

    args.out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(args.out / "adapter"))
    tokenizer.save_pretrained(str(args.out / "adapter"))
    report = {
        "task": args.task, "base": base, "train_examples": len(train_rows), "val_examples": len(val_rows),
        "max_seq_length": args.max_seq_length, "longest_example_tokens": max(train_lengths),
        "mean_example_tokens": round(sum(train_lengths) / len(train_lengths)),
        "epochs": args.epochs, "steps": result.global_step, "lr": args.lr, "rank": args.rank,
        "batch_size": args.batch_size, "grad_accum": args.grad_accum,
        "train_loss": round(result.training_loss, 4), "val_loss": metrics.get("eval_loss"),
        "load_seconds": round(loaded_s), "train_seconds": round(train_s),
        "peak_gpu_memory_gb": round(torch.cuda.max_memory_reserved() / 2**30, 2),
        "gpu": torch.cuda.get_device_name(0),
        "log": [r for r in trainer.state.log_history if "loss" in r or "eval_loss" in r],
    }
    (args.out / "train_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "log"}, indent=2))
    return 0


def gold_guard(data_dir: Path) -> None:
    """Refuse to train if any human-rated answer is in the training files."""
    sys.path.insert(0, str(ROOT))
    from finetune.judge_data import gold_answers, gold_overlap

    gold = gold_answers()
    for name in ("train.jsonl", "val.jsonl"):
        path = data_dir / name
        if path.exists():
            leaked = gold_overlap(read_jsonl(path), gold)
            if leaked:
                raise SystemExit(f"{name} contains human-rated answers ({leaked[:5]}); they are test data only.")


if __name__ == "__main__":
    raise SystemExit(main())
