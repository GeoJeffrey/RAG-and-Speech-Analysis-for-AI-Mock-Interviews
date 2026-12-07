"""Compare answer judges on the human-rated answers (test data only).

    python -m eval.judge_compare                                   # the four default judges
    python -m eval.judge_compare --gold eval/ratings/wed_r1.csv eval/ratings/wed_r2.csv
    python -m eval.judge_compare --model tuned=ollama/interview-judge --model current=ollama/qwen2.5:1.5b

Each judge scores every human-rated answer once with the app's rubric prompt
(core/scoring/judge.py), as the app would with samples=1. Reported per judge
and criterion, against the mean human score: quadratic weighted kappa (QWK),
Spearman and MAE; plus the share of replies that were valid JSON, the share
of answers where every criterion got the same score (a sign the judge is not
really reading the rubric), seconds per answer, and GPU memory for local
models. Writes eval/results/judge_compare.md and judge_compare.csv.

A judge whose model is not available (no API key, not in Ollama) is skipped
and listed as such. API judges go through the fine-tuning cache and budget
(finetune/teacher.py), so reruns do not pay twice.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.metrics import mae, quadratic_weighted_kappa, spearman  # noqa: E402

RESULTS = ROOT / "eval" / "results"
DEFAULT_GOLD_DIRS = (ROOT / "eval" / "gold", ROOT / "eval" / "ratings")
DEFAULT_MODELS = (
    "base-3b=ollama/interview-judge-base",
    "finetuned-3b=ollama/interview-judge",
    "current-1.5b=ollama/qwen2.5:1.5b",
    "groq-70b=groq/llama-3.3-70b-versatile",
)


# ── human ratings ─────────────────────────────────────────────────────────────
def load_ratings(paths: Sequence[Path]) -> tuple[dict[str, dict], dict[tuple[str, str], float]]:
    """Items (question, answer, type) and the mean human score per (item, criterion)."""
    items: dict[str, dict] = {}
    scores: dict[tuple[str, str], list[float]] = defaultdict(list)
    for path in paths:
        with path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if not row.get("answer") or not row.get("criterion") or not row.get("score"):
                    continue
                items[row["item_id"]] = {"question_type": row.get("question_type") or "technical",
                                         "question": row["question"], "answer": row["answer"]}
                scores[(row["item_id"], row["criterion"].strip().lower())].append(float(row["score"]))
    return items, {k: statistics.mean(v) for k, v in scores.items()}


def gold_files(given: Sequence[Path]) -> list[Path]:
    if given:
        return list(given)
    return sorted(p for d in DEFAULT_GOLD_DIRS if d.exists() for p in d.rglob("*.csv"))


# ── metrics ───────────────────────────────────────────────────────────────────
def agreement(model: dict[tuple[str, str], int], human: dict[tuple[str, str], float]) -> dict[str, dict]:
    """Per criterion and pooled ("all"): n, QWK (human mean rounded), Spearman, MAE."""
    pairs: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for key, h in human.items():
        if key in model:
            pairs[key[1]].append((model[key], h))
            pairs["all"].append((model[key], h))
    out = {}
    for crit, ps in sorted(pairs.items(), key=lambda kv: (kv[0] == "all", kv[0])):
        m, h = [p[0] for p in ps], [p[1] for p in ps]
        out[crit] = {"n": len(ps),
                     "qwk": round(quadratic_weighted_kappa(m, [round(x) for x in h]), 3) if len(ps) > 1 else None,
                     "spearman": round(spearman(m, h), 3) if len(ps) > 2 and len(set(m)) > 1 and len(set(h)) > 1 else None,
                     "mae": round(mae(m, h), 3)}
    return out


def same_score_rate(outputs: dict[str, dict[str, int]]) -> float | None:
    """Share of answers where every criterion got the same score."""
    scored = [s for s in outputs.values() if len(s) > 1]
    return round(sum(len(set(s.values())) == 1 for s in scored) / len(scored), 3) if scored else None


# ── running a judge ───────────────────────────────────────────────────────────
def judge_client(model: str):
    from core.llm.client import LLMClient
    from core.llm.config import ModelConfig, ModelRef, RoleConfig, load_config

    base = load_config()
    ref = ModelRef.parse(model)
    provider = base.providers.get(ref.provider)
    if provider is None:
        return None, f"unknown provider {ref.provider}"
    if provider.api_key_env:
        if not provider.api_key(base.env):
            return None, f"{provider.api_key_env} not set"
        from finetune.teacher import teacher_client

        return teacher_client(model, cache_dir=ROOT / "finetune" / "cache"), None
    judge = base.role("judge")
    role = RoleConfig("judge", ref, (), temperature=judge.temperature, max_tokens=judge.max_tokens, timeout_s=300)
    return LLMClient(ModelConfig(base.providers, {"judge": role}, base.env, base.pricing)), None


def ollama_has(model: str) -> bool:
    try:
        out = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    name = model.split("/", 1)[1]
    names = {line.split()[0] for line in out.splitlines()[1:] if line.strip()}
    return name in names or f"{name}:latest" in names


def ollama_vram_gb(model: str) -> float | None:
    try:
        import urllib.request

        data = json.loads(urllib.request.urlopen("http://localhost:11434/api/ps", timeout=5).read())
    except Exception:
        return None
    name = model.split("/", 1)[1]
    for m in data.get("models", []):
        if m["name"] in (name, f"{name}:latest"):
            return round(m.get("size_vram", 0) / 2**30, 2)
    return None


async def run_judge(label: str, model: str, items: dict[str, dict]) -> dict:
    from core.llm.client import LLMError
    from core.llm.jsonio import extract_json
    from core.scoring.judge import JudgeOutput, build_messages
    from core.scoring.rubrics import rubric_for

    if model.startswith("ollama/") and not ollama_has(model):
        return {"label": label, "model": model, "skipped": "not registered in Ollama"}
    client, problem = judge_client(model)
    if client is None:
        return {"label": label, "model": model, "skipped": problem}
    scores: dict[str, dict[str, int]] = {}
    valid = times = 0
    seconds: list[float] = []
    for item_id, it in items.items():
        rubric = rubric_for(it["question_type"])
        messages = build_messages(rubric, it["question"], it["answer"])
        started = time.perf_counter()
        try:
            result = await client.chat("judge", messages, json_mode=True)
        except LLMError as exc:
            print(f"  {label} {item_id}: {str(exc)[:120]}", file=sys.stderr)
            continue
        seconds.append(time.perf_counter() - started)
        times += 1
        try:
            parsed = JudgeOutput.model_validate(extract_json(result.text))
        except Exception:
            continue
        valid += 1
        scores[item_id] = {c.name.strip().lower(): int(c.score) for c in parsed.criteria if c.name.strip().lower() in rubric.names}
    return {"label": label, "model": model, "answers": len(items), "replies": times, "valid": valid,
            "scores": scores, "seconds": seconds, "vram_gb": ollama_vram_gb(model) if model.startswith("ollama/") else None}


# ── report ────────────────────────────────────────────────────────────────────
def summarise(run: dict, human: dict[tuple[str, str], float]) -> dict:
    if run.get("skipped"):
        return run
    flat = {(item, crit): s for item, crits in run["scores"].items() for crit, s in crits.items()}
    secs = run["seconds"]
    return {**run, "agreement": agreement(flat, human),
            "valid_json": round(run["valid"] / run["answers"], 3) if run["answers"] else None,
            "same_score": same_score_rate(run["scores"]),
            "seconds_per_answer": round(statistics.median(secs), 2) if secs else None}


def render(summaries: list[dict], gold: list[Path], n_items: int) -> tuple[str, list[list]]:
    lines = ["# Judge comparison", "",
             f"Human-rated answers: {n_items}, from {', '.join(p.name for p in gold)}. One judge call per answer, "
             "the app's rubric prompt; human score = mean of raters. QWK uses the rounded human mean.", "",
             "| Judge | Model | QWK (all) | Spearman (all) | MAE (all) | Valid JSON | All criteria same | s/answer | GPU memory |",
             "|---|---|---|---|---|---|---|---|---|"]
    rows = [["judge", "model", "criterion", "n", "qwk", "spearman", "mae", "valid_json", "same_score",
             "seconds_per_answer", "gpu_gb"]]
    fmt = lambda v, pct=False: "–" if v is None else (f"{v:.0%}" if pct else f"{v}")   # noqa: E731
    for s in summaries:
        if s.get("skipped"):
            lines.append(f"| {s['label']} | `{s['model']}` | skipped: {s['skipped']} | | | | | | |")
            continue
        a = s["agreement"].get("all", {})
        gpu = f"{s['vram_gb']} GB" if s.get("vram_gb") is not None else ("API" if not s["model"].startswith("ollama/") else "–")
        lines.append(f"| {s['label']} | `{s['model']}` | {fmt(a.get('qwk'))} | {fmt(a.get('spearman'))} | "
                     f"{fmt(a.get('mae'))} | {fmt(s['valid_json'], True)} | {fmt(s['same_score'], True)} | "
                     f"{fmt(s['seconds_per_answer'])} | {gpu} |")
        for crit, m in s["agreement"].items():
            rows.append([s["label"], s["model"], crit, m["n"], m["qwk"], m["spearman"], m["mae"],
                         s["valid_json"], s["same_score"], s["seconds_per_answer"], s.get("vram_gb")])
    lines += ["", "## Per criterion", "", "| Judge | Criterion | n | QWK | Spearman | MAE |", "|---|---|---|---|---|---|"]
    for s in summaries:
        for crit, m in (s.get("agreement") or {}).items():
            if crit != "all":
                lines.append(f"| {s['label']} | {crit} | {m['n']} | {fmt(m['qwk'])} | {fmt(m['spearman'])} | {fmt(m['mae'])} |")
    return "\n".join(lines) + "\n", rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gold", type=Path, nargs="*", default=[])
    ap.add_argument("--model", action="append", help="label=provider/model (repeat); default: the four judges")
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args(argv)
    from finetune.teacher import load_env

    load_env()
    gold = gold_files(args.gold)
    items, human = load_ratings(gold)
    if not items:
        print("No human-rated answers found.", file=sys.stderr)
        return 1
    summaries = []
    for spec in args.model or DEFAULT_MODELS:
        label, model = spec.split("=", 1)
        print(f"{label}: {model}", file=sys.stderr)
        summaries.append(summarise(asyncio.run(run_judge(label, model, items)), human))
    md, rows = render(summaries, gold, len(items))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "judge_compare.md").write_text(md, encoding="utf-8")
    with (args.out / "judge_compare.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
