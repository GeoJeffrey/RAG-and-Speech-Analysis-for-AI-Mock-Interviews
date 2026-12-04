"""Score a human-rated gold set with the current judge config and report
agreement with the humans (RQ2), plus human-human agreement as the ceiling.

Gold CSV columns: item_id, question_type, question, answer, rater_id, criterion, score (1-5)
One row per (item, rater, criterion). Two or more raters per item are needed
for the human-human baseline.

Usage (repo root):
    python -m eval.run_eval --gold eval/gold/my_gold.csv --samples 3 --label local-9b
    LLM_JUDGE_MODEL=groq/llama-3.3-70b-versatile python -m eval.run_eval --gold ... --label groq-70b
    python -m eval.run_eval --gold ... --judge-mode plain --label plain-baseline

--judge-mode plain runs the baseline judge (one holistic 1-10 score, no rubric,
one sample). Its overall score is mapped onto the 1-5 scale and compared with
each item's mean human score across criteria.

Each run writes eval/runs/<timestamp>-<label>.json and prints a summary table,
so local vs API judges, rubric versions and sample counts can be compared.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import itertools
import json
import statistics
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from core.llm import LLMClient, load_config
from core.scoring import rubric_for, score_answer, score_answer_plain

from .metrics import agreement_report

RUNS_DIR = Path(__file__).resolve().parent / "runs"


def load_gold(path: Path) -> tuple[dict[str, dict], dict[tuple[str, str], dict[str, float]]]:
    items: dict[str, dict] = {}
    ratings: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)   # (item, criterion) -> rater -> score
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            items[row["item_id"]] = {"question_type": row["question_type"], "question": row["question"],
                                     "answer": row["answer"]}
            ratings[(row["item_id"], row["criterion"].strip().lower())][row["rater_id"]] = float(row["score"])
    return items, ratings


def human_agreement(ratings: dict[tuple[str, str], dict[str, float]]) -> dict | None:
    """Pairwise agreement between raters, pooled: the realistic ceiling for the AI."""
    a, b = [], []
    for by_rater in ratings.values():
        for r1, r2 in itertools.combinations(sorted(by_rater), 2):
            a.append(by_rater[r1])
            b.append(by_rater[r2])
    return agreement_report(a, b) if len(a) >= 2 else None


def overall_to_five(overall: float) -> float:
    """0-100 overall score mapped back onto the 1-5 human rating scale."""
    return 1.0 + overall / 100.0 * 4.0


def item_human_means(ratings: dict[tuple[str, str], dict[str, float]]) -> dict[str, float]:
    """Each item's mean human score across criteria (criterion means averaged)."""
    per_item: dict[str, list[float]] = defaultdict(list)
    for (item_id, _), by_rater in ratings.items():
        per_item[item_id].append(statistics.fmean(by_rater.values()))
    return {k: statistics.fmean(v) for k, v in per_item.items()}


async def run(gold: Path, samples: int, label: str, limit: int | None, judge_mode: str = "rubric") -> dict:
    items, ratings = load_gold(gold)
    client = LLMClient(load_config())
    item_ids = sorted(items)[:limit] if limit else sorted(items)
    if judge_mode == "plain":
        samples = 1   # the baseline is single-sample by design

    ai_scores: dict[tuple[str, str], float] = {}
    ai_overall: dict[str, float] = {}
    latencies, failures, per_item = [], 0, {}
    for item_id in item_ids:
        item = items[item_id]
        started = time.perf_counter()
        if judge_mode == "plain":
            result = await score_answer_plain(client, item["question"], item["answer"])
        else:
            rubric = rubric_for(item["question_type"])
            result = await score_answer(client, rubric, item["question"], item["answer"], samples=samples)
        latencies.append(time.perf_counter() - started)
        per_item[item_id] = result.as_dict()
        if result.status != "ok":
            failures += 1
            continue
        ai_overall[item_id] = overall_to_five(result.overall)
        for name, c in result.criteria.items():
            ai_scores[(item_id, name)] = c.score

    ai, human = [], []
    by_criterion: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
    if judge_mode == "plain":
        # One holistic score per item: compare with the item's mean human score.
        human_means = item_human_means(ratings)
        for item_id in item_ids:
            if item_id in ai_overall and item_id in human_means:
                ai.append(ai_overall[item_id])
                human.append(human_means[item_id])
    else:
        for key, by_rater in ratings.items():
            if key[0] in item_ids and key in ai_scores:
                mean_human = statistics.fmean(by_rater.values())
                ai.append(ai_scores[key])
                human.append(mean_human)
                by_criterion[key[1]][0].append(ai_scores[key])
                by_criterion[key[1]][1].append(mean_human)

    config = client.config.describe()
    summary = {
        "label": label,
        "at": datetime.now().isoformat(timespec="seconds"),
        "gold": str(gold),
        "judge": config["judge"],
        "judge_mode": judge_mode,
        "samples": samples,
        "items": len(item_ids),
        "failed_items": failures,
        "latency_s_mean": round(statistics.fmean(latencies), 2) if latencies else None,
        "ai_vs_human": agreement_report(ai, human) if len(ai) >= 2 else None,
        "human_vs_human": human_agreement({k: v for k, v in ratings.items() if k[0] in item_ids}),
        "by_criterion": {k: agreement_report(a, h) for k, (a, h) in by_criterion.items() if len(a) >= 2},
        "per_item": per_item,
    }
    RUNS_DIR.mkdir(exist_ok=True)
    out = RUNS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{label}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["output_file"] = str(out)
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gold", type=Path, default=Path("eval/gold/sample_gold.csv"))
    p.add_argument("--samples", type=int, default=3)
    p.add_argument("--label", default="run")
    p.add_argument("--limit", type=int)
    p.add_argument("--judge-mode", choices=["rubric", "plain"], default="rubric",
                   help="rubric: per-criterion rubric judge (default); plain: holistic 1-10 baseline, one sample")
    args = p.parse_args()
    s = asyncio.run(run(args.gold, args.samples, args.label, args.limit, judge_mode=args.judge_mode))
    print(f"\nJudge: {s['judge']['active']} ({s['judge']['mode']}), judge_mode={s['judge_mode']}, "
          f"samples={s['samples']}, "
          f"items={s['items']}, failed={s['failed_items']}, mean latency={s['latency_s_mean']} s")
    print(f"{'comparison':<16}{'n':>5}{'QWK':>8}{'95% CI':>16}{'Spearman':>10}{'MAE':>7}")
    for name in ("ai_vs_human", "human_vs_human"):
        r = s[name]
        if r:
            ci = f"[{r['qwk_ci_low']}, {r['qwk_ci_high']}]"
            print(f"{name:<16}{r['n']:>5}{r['qwk']:>8}{ci:>16}{r['spearman']:>10}{r['mae']:>7}")
    print(f"\nFull results: {s['output_file']}")


if __name__ == "__main__":
    main()
