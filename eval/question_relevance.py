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

3. Blind sheets (the RQ1 rating round): one CSV per rater with the items in a
   rater-specific random order and nothing that says where a question came from,
   plus a key file that links each item to its source. --include-compare adds
   the questions both interviewer models wrote in eval/chat_compare.py (20
   held-out sessions; sources "model:interview-chat" and
   "model:interview-chat-base"), mixed with the app's questions.

       python -m eval.question_relevance export --blind --round rq1 --raters r1 r2 r3 \
           --include-compare eval/results/chat_compare.csv
       python -m eval.question_relevance report --key eval/rating_sheets/rq1/rq1_key.csv \
           eval/rating_sheets/rq1/rq1_r1.csv eval/rating_sheets/rq1/rq1_r2.csv

   With both interviewer models in the ratings, the report also gives the
   switch decision for ollama/interview-chat (finetune/README.md): switch only
   if its mean human relevance is higher than interview-chat-base's and the 95%
   bootstrap interval of the difference is above 0.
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
SHEETS_DIR = ROOT / "eval" / "rating_sheets"
BLIND_COLUMNS = ["rater_id", "item_id", "role", "skill", "question", "relevance_1to5", "specificity_1to5", "comment"]
KEY_COLUMNS = ["item_id", "session_id", "turn_id", "role", "retrieval_mode", "skill", "difficulty", "question",
               "source", "grounding"]
TUNED, BASE = "model:interview-chat", "model:interview-chat-base"
COMPARE_SOURCES = {"tuned": TUNED, "base": BASE}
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


async def load_from_db(sessions: int | None) -> list[dict[str, Any]]:
    sys.path.insert(0, str(ROOT / "apps" / "api"))
    from app.db import SessionLocal, engine

    try:
        async with SessionLocal() as db:
            return await collect(db, sessions)
    finally:
        await engine.dispose()


async def export(out: Path, sessions: int | None) -> int:
    return write_csv(await load_from_db(sessions), out)


# ── blind sheets ────────────────────────────────────────────────────────────
def compare_rows(path: Path, roles: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """The questions both interviewer models wrote in eval/chat_compare.py, as RQ1 rows.
    Questions the model failed to write (empty) are left out."""
    if roles is None:
        from finetune.profiles import held_out_profiles

        roles = {p.id: p.role for p in held_out_profiles()}
    rows = []
    with path.open(newline="", encoding="utf-8") as f:
        for n, r in enumerate(csv.DictReader(f)):
            if not (r.get("question") or "").strip() or r.get("label") not in COMPARE_SOURCES:
                continue
            rows.append({"session_id": f"compare-{r['label']}-{r['session']}", "turn_id": n,
                         "role": roles.get(r["profile"], r["profile"]), "retrieval_mode": "hybrid",
                         "skill": r["skill"], "difficulty": "", "question": r["question"].strip(),
                         "source": COMPARE_SOURCES[r["label"]], "grounding": ""})
    return rows


def blind_item_id(row: dict[str, Any]) -> str:
    import hashlib

    return "q" + hashlib.sha256(f"{row['session_id']}:{row['turn_id']}".encode("utf-8")).hexdigest()[:8]


def blind_sheets(rows: Sequence[dict[str, Any]], raters: Sequence[str]) -> tuple[dict[str, list[dict]], list[dict]]:
    """Per-rater sheets (items shuffled per rater, no source, retrieval mode or grounding) and the key."""
    import random

    key = [{**{k: r.get(k, "") for k in KEY_COLUMNS}, "item_id": blind_item_id(r)} for r in rows]
    sheets = {}
    for rater in raters:
        order = list(key)
        random.Random(f"rq1:{rater}").shuffle(order)
        sheets[rater] = [{"rater_id": rater, "item_id": k["item_id"], "role": k["role"], "skill": k["skill"],
                          "question": k["question"], "relevance_1to5": "", "specificity_1to5": "", "comment": ""}
                         for k in order]
    return sheets, key


def write_rows(rows: Iterable[dict[str, Any]], out: Path, columns: Sequence[str], *, for_excel: bool = False) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with out.open("w", newline="", encoding="utf-8-sig" if for_excel else "utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in columns})
            n += 1
    return n


def join_key(rows: Iterable[dict[str, str]], key_path: Path) -> list[dict[str, str]]:
    """Blind ratings joined with the key, in the column layout summarise() reads."""
    with key_path.open(newline="", encoding="utf-8-sig") as f:
        key = {k["item_id"]: k for k in csv.DictReader(f)}
    out = []
    for r in rows:
        k = key.get(r.get("item_id", ""))
        if k is None:
            raise ValueError(f"item {r.get('item_id')!r} is not in {key_path}")
        out.append({**k, "rater_id": r.get("rater_id", ""), "relevance_1to5": r.get("relevance_1to5", ""),
                    "specificity_1to5": r.get("specificity_1to5", "")})
    return out


def diff_ci(a: Sequence[float], b: Sequence[float], n_boot: int = 2000, seed: int = 0,
            alpha: float = 0.05) -> dict[str, Any]:
    """mean(a) - mean(b) with a percentile-bootstrap interval (the two groups resampled separately)."""
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if len(x) < 2 or len(y) < 2:
        return {"diff": None, "ci_low": None, "ci_high": None}
    rng = np.random.default_rng(seed)
    d = x[rng.integers(0, len(x), (n_boot, len(x)))].mean(axis=1) - y[rng.integers(0, len(y), (n_boot, len(y)))].mean(axis=1)
    return {"diff": round(float(x.mean() - y.mean()), 3), "ci_low": round(float(np.quantile(d, alpha / 2)), 3),
            "ci_high": round(float(np.quantile(d, 1 - alpha / 2)), 3)}


def interviewer_decision(questions: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The switch rule for ollama/interview-chat: human relevance higher than interview-chat-base,
    with the 95% bootstrap interval of the difference above 0. None if either model has no ratings."""
    tuned = [q["relevance_1to5"] for q in questions if q["source"] == TUNED and q["relevance_1to5"] is not None]
    base = [q["relevance_1to5"] for q in questions if q["source"] == BASE and q["relevance_1to5"] is not None]
    if not tuned or not base:
        return None
    d = diff_ci(tuned, base)
    switch = d["diff"] is not None and d["diff"] > 0 and d["ci_low"] > 0
    return {"tuned_n": len(tuned), "base_n": len(base), **d, "switch": switch}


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
        with path.open(newline="", encoding="utf-8-sig") as f:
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
    out: dict[str, Any] = {"questions": len(questions), "interviewer_decision": interviewer_decision(questions)}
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


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export", help="write questions of recent sessions to a CSV for rating")
    e.add_argument("--sessions", type=int, help="most recent N sessions (default: all)")
    e.add_argument("--out", type=Path, default=Path("eval/gold/questions.csv"))
    e.add_argument("--blind", action="store_true", help="write blind per-rater sheets and a key instead")
    e.add_argument("--round", default="rq1", help="blind: sheets go to eval/rating_sheets/<round>/")
    e.add_argument("--raters", nargs="+", default=["r1", "r2", "r3"], help="blind: rater ids")
    e.add_argument("--include-compare", type=Path, help="blind: add both interviewer models' questions "
                                                         "from eval/results/chat_compare.csv")
    r = sub.add_parser("report", help="mean +/- 95%% CI per source from rated CSVs")
    r.add_argument("ratings", type=Path, nargs="+")
    r.add_argument("--key", type=Path, help="the key of blind sheets (rq1_key.csv)")
    r.add_argument("--label", default="relevance")
    args = p.parse_args(argv)

    if args.command == "export" and args.blind:
        rows = asyncio.run(load_from_db(args.sessions))
        if args.include_compare:
            rows += compare_rows(args.include_compare)
        if not rows:
            print("No questions to export.", file=sys.stderr)
            return 1
        sheets, key = blind_sheets(rows, args.raters)
        out = SHEETS_DIR / args.round
        for rater, sheet in sheets.items():
            write_rows(sheet, out / f"{args.round}_{rater}.csv", BLIND_COLUMNS, for_excel=True)
        write_rows(key, out / f"{args.round}_key.csv", KEY_COLUMNS)
        by_source = defaultdict(int)
        for k in key:
            by_source[k["source"]] += 1
        print(f"{len(key)} questions (" + ", ".join(f"{s} {n}" for s, n in sorted(by_source.items())) + ")")
        print(f"Sheets: {out}/{args.round}_<rater>.csv; key: {out}/{args.round}_key.csv (do not give it to raters)")
        return 0
    if args.command == "export":
        n = asyncio.run(export(args.out, args.sessions))
        print(f"Wrote {n} questions to {args.out}. Give each rater a copy to fill in.")
        return 0

    ratings = read_ratings(args.ratings)
    if args.key:
        ratings = join_key(ratings, args.key)
    s = summarise(ratings)
    print(f"\n{s['questions']} rated questions. Mean [95% CI]:")
    for grouping in ("by_source", "by_retrieval_mode", "by_source_and_retrieval"):
        print(f"\n{grouping}")
        print(f"{'group':<22}{'n':>5}  {'relevance':<24}{'specificity':<24}")
        for g, m in s[grouping].items():
            print(f"{g:<22}{m['relevance_1to5']['n']:>5}  {_fmt(m['relevance_1to5']):<24}{_fmt(m['specificity_1to5']):<24}")
    RUNS_DIR.mkdir(exist_ok=True)
    out = RUNS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{args.label}.json"
    out.write_text(json.dumps({"ratings": [str(x) for x in args.ratings], **s}, indent=2), encoding="utf-8")
    d = s["interviewer_decision"]
    if d:
        print(f"\ninterview-chat vs interview-chat-base, human relevance: difference {d['diff']} "
              f"[{d['ci_low']}, {d['ci_high']}] ({d['tuned_n']} vs {d['base_n']} questions) -> "
              + ("switch chat and qgen to ollama/interview-chat" if d["switch"] else "keep the current interviewer"))
    print(f"\nFull results: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
