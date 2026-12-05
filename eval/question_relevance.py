"""RQ1: are generated questions more relevant and specific than bank questions?

1. Export the main questions (follow-ups left out) of recent sessions to a CSV
   for human rating. Each rater fills a copy: rater_id, relevance_1to5 and
   specificity_1to5 (1 = generic / off-target, 5 = clearly about this role,
   JD and resume). Columns that say which arm produced a question
   (source, retrieval_mode) can be hidden from raters for a blind rating.

       python -m eval.question_relevance export --sessions 40 --out eval/gold/questions.csv

   Reads the API database (DATABASE_URL, as the API does).

2. Read the rated copies back and report mean +/- 95% CI per question source
   (generated / bank / fallback), per retrieval mode (hybrid / none), and per
   source x retrieval mode. Raters are averaged per question first, so each
   question counts once; the CI is a percentile bootstrap over questions.

       python -m eval.question_relevance report eval/gold/questions_r1.csv eval/gold/questions_r2.csv
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = Path(__file__).resolve().parent / "runs"
COLUMNS = ["session_id", "turn_id", "role", "retrieval_mode", "skill", "difficulty", "question", "source",
           "grounding", "rater_id", "relevance_1to5", "specificity_1to5"]
METRICS = ("relevance_1to5", "specificity_1to5")


# ── export ──────────────────────────────────────────────────────────────────
async def collect(db: Any, sessions: int | None = None) -> list[dict[str, Any]]:
    """Main questions of the most recent sessions, oldest question first."""
    from sqlalchemy import select

    from app.models import InterviewSession, Turn

    stmt = select(InterviewSession).order_by(InterviewSession.started_at.desc())
    if sessions:
        stmt = stmt.limit(sessions)
    rows: list[dict[str, Any]] = []
    for s in (await db.execute(stmt)).scalars().all():
        turns = (await db.execute(select(Turn).where(Turn.session_id == s.id, Turn.is_followup.is_(False))
                                  .order_by(Turn.seq))).scalars().all()
        for t in turns:
            rows.append({
                "session_id": str(s.id), "turn_id": t.id, "role": s.role_title, "retrieval_mode": s.retrieval_mode,
                "skill": t.skill, "difficulty": t.difficulty, "question": t.question_text,
                "source": t.question_source, "grounding": t.grounding or "",
                "rater_id": "", "relevance_1to5": "", "specificity_1to5": "",
            })
    return rows


def write_csv(rows: Iterable[dict[str, Any]], out: Path) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in COLUMNS})
            n += 1
    return n


async def export(out: Path, sessions: int | None) -> int:
    sys.path.insert(0, str(ROOT / "apps" / "api"))
    from app.db import SessionLocal, engine

    try:
        async with SessionLocal() as db:
            return write_csv(await collect(db, sessions), out)
    finally:
        await engine.dispose()


# ── report ──────────────────────────────────────────────────────────────────
def mean_ci(values: Sequence[float], n_boot: int = 2000, seed: int = 0, alpha: float = 0.05) -> dict[str, Any]:
    """Mean with a percentile-bootstrap confidence interval."""
    x = np.asarray(values, dtype=float)
    if len(x) == 0:
        return {"n": 0, "mean": None, "ci_low": None, "ci_high": None}
    if len(x) == 1:
        return {"n": 1, "mean": round(float(x[0]), 3), "ci_low": None, "ci_high": None}
    rng = np.random.default_rng(seed)
    means = x[rng.integers(0, len(x), (n_boot, len(x)))].mean(axis=1)
    return {"n": len(x), "mean": round(float(x.mean()), 3),
            "ci_low": round(float(np.quantile(means, alpha / 2)), 3),
            "ci_high": round(float(np.quantile(means, 1 - alpha / 2)), 3)}


def read_ratings(paths: Sequence[Path]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in paths:
        with path.open(newline="", encoding="utf-8") as f:
            rows.extend(csv.DictReader(f))
    return rows


def per_question(rows: Iterable[dict[str, str]]) -> list[dict[str, Any]]:
    """One record per question, each metric averaged over the raters who rated it."""
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        scores = {m: row.get(m, "").strip() for m in METRICS}
        if not any(scores.values()):
            continue   # not rated
        key = f"{row['session_id']}:{row['turn_id']}"
        q = grouped.setdefault(key, {"source": row["source"], "retrieval_mode": row["retrieval_mode"],
                                     **{m: [] for m in METRICS}})
        for m, v in scores.items():
            if v:
                q[m].append(float(v))
    return [{**q, **{m: statistics.fmean(q[m]) if q[m] else None for m in METRICS}} for q in grouped.values()]


def summarise(rows: Iterable[dict[str, str]]) -> dict[str, Any]:
    questions = per_question(rows)
    groupings = {
        "by_source": lambda q: q["source"],
        "by_retrieval_mode": lambda q: q["retrieval_mode"],
        "by_source_and_retrieval": lambda q: f"{q['source']}/{q['retrieval_mode']}",
    }
    out: dict[str, Any] = {"questions": len(questions)}
    for name, key in groupings.items():
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for q in questions:
            groups[key(q)].append(q)
        out[name] = {
            g: {m: mean_ci([q[m] for q in qs if q[m] is not None]) for m in METRICS}
            for g, qs in sorted(groups.items())
        }
    return out


def _fmt(r: dict[str, Any]) -> str:
    if r["mean"] is None:
        return "—"
    ci = f" [{r['ci_low']}, {r['ci_high']}]" if r["ci_low"] is not None else ""
    return f"{r['mean']:.2f}{ci}"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export", help="write questions of recent sessions to a CSV for rating")
    e.add_argument("--sessions", type=int, help="most recent N sessions (default: all)")
    e.add_argument("--out", type=Path, default=Path("eval/gold/questions.csv"))
    r = sub.add_parser("report", help="mean +/- 95%% CI per source from rated CSVs")
    r.add_argument("ratings", type=Path, nargs="+")
    r.add_argument("--label", default="relevance")
    args = p.parse_args()

    if args.command == "export":
        n = asyncio.run(export(args.out, args.sessions))
        print(f"Wrote {n} questions to {args.out}. Give each rater a copy to fill in.")
        return

    s = summarise(read_ratings(args.ratings))
    print(f"\n{s['questions']} rated questions. Mean [95% CI]:")
    for grouping in ("by_source", "by_retrieval_mode", "by_source_and_retrieval"):
        print(f"\n{grouping}")
        print(f"{'group':<22}{'n':>5}  {'relevance':<24}{'specificity':<24}")
        for g, m in s[grouping].items():
            print(f"{g:<22}{m['relevance_1to5']['n']:>5}  {_fmt(m['relevance_1to5']):<24}{_fmt(m['specificity_1to5']):<24}")
    RUNS_DIR.mkdir(exist_ok=True)
    out = RUNS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{args.label}.json"
    out.write_text(json.dumps({"ratings": [str(x) for x in args.ratings], **s}, indent=2), encoding="utf-8")
    print(f"\nFull results: {out}")


if __name__ == "__main__":
    main()
