"""RQ4: does telling the judge how the answer was spoken bring it closer to human raters?

    python -m eval.speech_ablation --gold eval/gold/sample_gold.csv     # now (text only: fillers)
    python -m eval.speech_ablation --gold eval/ratings/wed1.csv         # Wednesday's real ratings

The same answers are scored twice with the app's judge prompt and rubric
(core/scoring/judge): once as the app does today (no speech features), and once
with one extra line after the transcript:

    Delivery (measured from the audio): speaking rate 138 words/min; fillers 4.2% of words;
    2 pauses over 2 s; mean pause 0.9 s; pitch variation 3.1 semitones.

Speech features come from the database when the ratings have a key
(eval/rating_sheets/<round>/key.csv, written by eval.rating_sheets export, which
links each item to its turn and that turn's TurnSignals row). Without a key,
for example the sample gold file, only what the transcript shows is used: the
filler rate (core.speech.detect_fillers); optional gold columns wpm,
long_pause_count, mean_pause_s and pitch_variation_st are used when present.

Agreement with the human ratings (the mean over raters, per item and
criterion) for both: quadratic weighted kappa and MAE, and the difference
(with minus without) with a 95% paired bootstrap interval over items.
Writes eval/results/speech_ablation.md and .csv. Every call is cached
(finetune/cache) and resumes after Groq's daily limit.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.metrics import mae, quadratic_weighted_kappa  # noqa: E402

RESULTS = ROOT / "eval" / "results"
SHEETS_DIR = ROOT / "eval" / "rating_sheets"
FEATURES = ("wpm", "filler_rate_pct", "long_pause_count", "mean_pause_s", "pitch_variation_st")
CONDITIONS = ("without", "with")


# ── the human ratings ─────────────────────────────────────────────────────────
def load_gold(path: Path) -> tuple[dict[str, dict], dict[tuple[str, str], float]]:
    """Items (question, answer, type, any speech columns) and the mean human score per (item, criterion)."""
    items: dict[str, dict] = {}
    scores: dict[tuple[str, str], list[float]] = defaultdict(list)
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            items.setdefault(row["item_id"], {"question_type": row["question_type"], "question": row["question"],
                                              "answer": row["answer"],
                                              **{k: row[k] for k in FEATURES if row.get(k, "").strip()}})
            if row.get("score", "").strip():
                scores[(row["item_id"], row["criterion"].strip().lower())].append(float(row["score"]))
    return items, {k: statistics.fmean(v) for k, v in scores.items()}


def default_key(gold: Path) -> Path:
    """eval/ratings/<round>.csv -> eval/rating_sheets/<round>/key.csv"""
    return SHEETS_DIR / gold.stem / "key.csv"


# ── speech features ───────────────────────────────────────────────────────────
def text_features(answer: str, given: dict[str, Any]) -> dict[str, float]:
    """What the transcript alone shows (the filler rate), plus any feature columns in the gold file."""
    from core.speech import detect_fillers

    out: dict[str, float] = {"filler_rate_pct": round(detect_fillers(answer).filler_rate_pct, 1)}
    for k in FEATURES:
        if given.get(k) not in (None, ""):
            out[k] = float(given[k])
    return out


async def db_features(key_path: Path) -> dict[str, dict[str, float]]:
    """Measured features per rated item, from TurnSignals through the rating key."""
    sys.path.insert(0, str(ROOT / "apps" / "api"))
    from sqlalchemy import select

    from app.db import SessionLocal, engine
    from app.models import TurnSignals

    with key_path.open(newline="", encoding="utf-8-sig") as f:
        turn_of = {row["item_id"]: int(row["turn_id"]) for row in csv.DictReader(f)}
    out: dict[str, dict[str, float]] = {}
    try:
        async with SessionLocal() as db:
            rows = (await db.execute(select(TurnSignals).where(TurnSignals.turn_id.in_(list(turn_of.values()))))).scalars().all()
    finally:
        await engine.dispose()
    by_turn = {r.turn_id: r for r in rows}
    for item, turn in turn_of.items():
        s = by_turn.get(turn)
        if s is None:
            continue
        feats = {k: getattr(s, k) for k in FEATURES if getattr(s, k) is not None}
        if not s.spoken:   # typed answer: only the filler rate means anything
            feats = {"filler_rate_pct": s.filler_rate_pct}
        out[item] = {k: round(float(v), 2) for k, v in feats.items()}
    return out


def delivery_line(features: dict[str, float]) -> str:
    """The one line added to the judge prompt; only the features that were measured."""
    parts = []
    if "wpm" in features:
        parts.append(f"speaking rate {features['wpm']:.0f} words/min")
    if "filler_rate_pct" in features:
        parts.append(f"fillers {features['filler_rate_pct']:.1f}% of words")
    if "long_pause_count" in features:
        parts.append(f"{int(features['long_pause_count'])} pauses over 2 s")
    if "mean_pause_s" in features:
        parts.append(f"mean pause {features['mean_pause_s']:.1f} s")
    if "pitch_variation_st" in features:
        parts.append(f"pitch variation {features['pitch_variation_st']:.1f} semitones")
    source = "measured from the audio" if set(features) - {"filler_rate_pct"} else "from the transcript"
    return f"Delivery ({source}): " + "; ".join(parts) + "." if parts else ""


def messages_for(rubric: Any, question: str, answer: str, delivery: str = "") -> list[dict[str, str]]:
    """The app's judge messages; with speech features, the delivery line follows the transcript."""
    from core.scoring.judge import build_messages

    msgs = build_messages(rubric, question, answer)
    if delivery:
        msgs[-1] = {**msgs[-1], "content": msgs[-1]["content"] + "\n" + delivery}
    return msgs


# ── agreement ─────────────────────────────────────────────────────────────────
def agreement(pairs: Sequence[tuple[float, float]]) -> dict[str, float]:
    ai, human = [p[0] for p in pairs], [p[1] for p in pairs]
    return {"n": len(pairs), "qwk": round(quadratic_weighted_kappa(ai, human), 3), "mae": round(mae(ai, human), 3)}


def paired_difference(by_item: dict[str, list[tuple[float, float, float]]], n_boot: int = 2000,
                      seed: int = 0) -> dict[str, Any]:
    """(with - without) for QWK and MAE; items are resampled, so an item's criteria stay together.
    by_item: item -> [(score without, score with, human mean), ...]"""
    items = sorted(by_item)

    def metrics(chosen: Sequence[str]) -> tuple[float, float]:
        rows = [r for i in chosen for r in by_item[i]]
        human = [r[2] for r in rows]
        dq = quadratic_weighted_kappa([r[1] for r in rows], human) - quadratic_weighted_kappa([r[0] for r in rows], human)
        dm = mae([r[1] for r in rows], human) - mae([r[0] for r in rows], human)
        return dq, dm

    dq, dm = metrics(items)
    out = {"qwk_diff": round(dq, 3), "mae_diff": round(dm, 3), "qwk_ci": (None, None), "mae_ci": (None, None)}
    if len(items) >= 2:
        rng = np.random.default_rng(seed)
        boots = [metrics([items[k] for k in rng.integers(0, len(items), len(items))]) for _ in range(n_boot)]
        q = [b[0] for b in boots if not np.isnan(b[0])]
        m = [b[1] for b in boots]
        out["qwk_ci"] = (round(float(np.quantile(q, 0.025)), 3), round(float(np.quantile(q, 0.975)), 3)) if q else (None, None)
        out["mae_ci"] = (round(float(np.quantile(m, 0.025)), 3), round(float(np.quantile(m, 0.975)), 3))
    return out


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def report(rows: Sequence[dict[str, Any]], *, gold: Path, judge: str, feature_source: str, items_wanted: int,
           out: Path) -> str:
    """rows: one per (item, criterion) with score_without, score_with, human."""
    by_item: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    for r in rows:
        by_item[r["item_id"]].append((r["score_without"], r["score_with"], r["human"]))
    n_items = len(by_item)
    lines = ["# RQ4: the judge with and without speech features", "",
             f"Ratings: `{_rel(gold)}` ({n_items} items"
             + (f" of {items_wanted}; partial, rerun to resume" if n_items < items_wanted else "")
             + f", {len(rows)} item x criterion pairs; human score = mean over raters). Judge: the app's prompt "
             f"and rubric on {judge}, one sample per condition. Speech features: {feature_source}.", ""]
    if not rows:
        lines.append("No scored items yet.")
    else:
        a_without = agreement([(r["score_without"], r["human"]) for r in rows])
        a_with = agreement([(r["score_with"], r["human"]) for r in rows])
        d = paired_difference(by_item)
        ci = lambda c: f" [{c[0]:+}, {c[1]:+}]" if c[0] is not None else ""   # noqa: E731
        lines += ["| Judge | QWK | MAE |", "|---|---|---|",
                  f"| without speech features (the app today) | {a_without['qwk']} | {a_without['mae']} |",
                  f"| with speech features | {a_with['qwk']} | {a_with['mae']} |",
                  f"| difference (with - without), 95% paired bootstrap over items | {d['qwk_diff']:+}{ci(d['qwk_ci'])} "
                  f"| {d['mae_diff']:+}{ci(d['mae_ci'])} |", "",
                  "Higher QWK and lower MAE are better. "
                  + ("Too few items for an interval." if d["qwk_ci"][0] is None else
                     "An interval that excludes 0 is a clear difference.")]
    out.mkdir(parents=True, exist_ok=True)
    (out / "speech_ablation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (out / "speech_ablation.csv").open("w", newline="", encoding="utf-8") as f:
        cols = ["item_id", "criterion", "human", "score_without", "score_with", "delivery"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in cols} for r in rows)
    return "\n".join(lines)


# ── scoring ───────────────────────────────────────────────────────────────────
ScoreFn = Callable[[str, str, str, str], Awaitable["dict[str, float] | None"]]


def judge_score_fn(client: Any, samples: int) -> ScoreFn:
    from core.scoring.judge import JudgeOutput, aggregate
    from core.scoring.rubrics import rubric_for

    async def score(question_type: str, question: str, answer: str, delivery: str) -> dict[str, float] | None:
        rubric = rubric_for(question_type)
        msgs = messages_for(rubric, question, answer, delivery)
        outputs = []
        for _ in range(samples):
            try:
                out, _ = await client.chat_json("judge", msgs, JudgeOutput)
                outputs.append(out)
            except Exception as exc:   # LLMError; DailyLimitReached is a BaseException and passes through
                print(f"judge failed: {str(exc)[:120]}", file=sys.stderr)
        crit = aggregate(rubric, answer, outputs) if outputs else {}
        return {name: c.score for name, c in crit.items()} or None

    return score


async def score_all(items: dict[str, dict], human: dict[tuple[str, str], float], features: dict[str, dict],
                    score: ScoreFn, rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Appends to `rows` as it goes, so a run stopped by a daily limit keeps what it scored."""
    rows = [] if rows is None else rows
    for item_id, it in items.items():
        delivery = delivery_line(features.get(item_id, {}))
        without = await score(it["question_type"], it["question"], it["answer"], "")
        with_ = await score(it["question_type"], it["question"], it["answer"], delivery) if delivery else without
        if not without or not with_:
            continue
        for crit in sorted(set(without) & set(with_)):
            if (item_id, crit) in human:
                rows.append({"item_id": item_id, "criterion": crit, "human": round(human[(item_id, crit)], 3),
                             "score_without": without[crit], "score_with": with_[crit], "delivery": delivery})
    return rows


async def run(args) -> int:
    from finetune.teacher import DailyLimitReached, teacher_client

    items, human = load_gold(args.gold)
    key = args.key or default_key(args.gold)
    if key.exists():
        features = await db_features(key)
        source = f"measured, from the database through `{_rel(key)}` ({len(features)} of {len(items)} items)"
    else:
        features = {i: text_features(it["answer"], it) for i, it in items.items()}
        source = "from the transcript only (filler rate; no audio for these items)"
    score = judge_score_fn(teacher_client(args.judge), args.samples)
    rows: list[dict[str, Any]] = []
    try:
        await score_all(items, human, features, score, rows)
    except DailyLimitReached as e:
        # Everything scored so far is in the cache: the rerun replays it and carries on.
        print(f"Stopped early: {e}. Run the same command again later; finished calls come from the cache.",
              file=sys.stderr)
    print(report(rows, gold=args.gold, judge=args.judge, feature_source=source, items_wanted=len(items), out=args.out))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gold", type=Path, default=ROOT / "eval" / "gold" / "sample_gold.csv",
                    help="human ratings: eval/gold/sample_gold.csv or eval/ratings/<round>.csv")
    ap.add_argument("--key", type=Path, help="default: eval/rating_sheets/<round>/key.csv when it exists")
    ap.add_argument("--judge", default="groq/openai/gpt-oss-120b")
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args(argv)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
