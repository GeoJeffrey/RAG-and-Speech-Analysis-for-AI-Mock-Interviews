"""Rating sheets for human scoring of interview answers (the test data for the judge).

1. Export: one blind CSV per rater, one row per answer x rubric criterion, with
   the rubric's description and anchors next to an empty score. No model
   scores and no experiment conditions are shown. A separate key file links
   each item to its session and conditions; do not give it to raters.

       python -m eval.rating_sheets export --round wed1 --raters r1 r2 r3 [--sessions 20] [--since 2026-12-08]

   Writes eval/rating_sheets/<round>/<rater>.csv and eval/rating_sheets/<round>/key.csv.

2. Import: check the filled sheets (every score an integer 1-5, nothing
   missing, items and criteria match the key) and merge them into
   eval/ratings/<round>.csv, the format eval/judge_compare.py and
   eval/run_eval.py read.

       python -m eval.rating_sheets import --round wed1 eval/rating_sheets/wed1/r1.csv eval/rating_sheets/wed1/r2.csv

   Problems are listed by file and line; nothing is written until every sheet
   is complete (or --allow-incomplete, which skips blank scores).

Reads the API database (DATABASE_URL, as the API does). See docs/RATING.md.
Sheets and ratings contain participants' answers: they are git-ignored.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import itertools
import random
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.scoring.rubrics import rubric_for  # noqa: E402

SHEETS_DIR = ROOT / "eval" / "rating_sheets"
RATINGS_DIR = ROOT / "eval" / "ratings"
SHEET_COLUMNS = ["rater_id", "item_id", "question_type", "question", "answer", "criterion",
                 "what_it_means", "anchors", "score", "comment"]
KEY_COLUMNS = ["item_id", "session_id", "turn_id", "seq", "is_followup", "question_type", "question", "answer",
               "question_source", "retrieval_mode", "judge_mode", "policy", "round_type", "study_condition", "started_at"]
RATING_COLUMNS = ["item_id", "question_type", "question", "answer", "rater_id", "criterion", "score", "comment"]


# ── items ─────────────────────────────────────────────────────────────────────
def item_id(session_id: str, turn_id: int | str) -> str:
    """A short id that does not reveal the order or the session."""
    return "i" + hashlib.sha256(f"{session_id}:{turn_id}".encode("utf-8")).hexdigest()[:8]


async def collect(db: Any, sessions: int | None = None, since: datetime | None = None) -> list[dict[str, Any]]:
    """Every answered turn (follow-ups included) of completed sessions, newest sessions first."""
    from sqlalchemy import select

    from app.models import InterviewSession, Turn

    stmt = select(InterviewSession).where(InterviewSession.status == "completed")
    if since is not None:
        stmt = stmt.where(InterviewSession.started_at >= since)
    stmt = stmt.order_by(InterviewSession.started_at.desc())
    if sessions:
        stmt = stmt.limit(sessions)
    items: list[dict[str, Any]] = []
    for s in (await db.execute(stmt)).scalars().all():
        turns = (await db.execute(select(Turn).where(Turn.session_id == s.id).order_by(Turn.seq))).scalars().all()
        for t in turns:
            if not (t.answer_text or "").strip():
                continue
            items.append({
                "item_id": item_id(str(s.id), t.id), "session_id": str(s.id), "turn_id": t.id, "seq": t.seq,
                "is_followup": t.is_followup, "question_type": t.question_type, "question": t.question_text,
                "answer": t.answer_text.strip(), "question_source": t.question_source,
                "retrieval_mode": s.retrieval_mode, "judge_mode": s.judge_mode, "policy": s.policy,
                "round_type": s.round_type, "study_condition": s.study_condition or "",
                "started_at": s.started_at.isoformat() if s.started_at else "",
            })
    return items


# ── export ────────────────────────────────────────────────────────────────────
def sheet_rows(items: Sequence[dict[str, Any]], rater: str) -> list[dict[str, str]]:
    """One blind sheet: items in a rater-specific random order, criteria in rubric order."""
    order = list(items)
    random.Random(f"rating:{rater}").shuffle(order)
    rows = []
    for it in order:
        rubric = rubric_for(it["question_type"])
        for c in rubric.criteria:
            anchors = "; ".join(f"{k} = {v}" for k, v in sorted(c.anchors.items()))
            rows.append({"rater_id": rater, "item_id": it["item_id"], "question_type": rubric.id,
                         "question": it["question"], "answer": it["answer"], "criterion": c.name,
                         "what_it_means": c.description, "anchors": anchors, "score": "", "comment": ""})
    return rows


def write_csv(rows: Iterable[dict[str, Any]], path: Path, columns: Sequence[str], *, for_excel: bool = False) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    # Sheets for raters get a byte-order mark so Excel opens them as UTF-8; files read by the
    # eval scripts do not.
    with path.open("w", newline="", encoding="utf-8-sig" if for_excel else "utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in columns})
            n += 1
    return n


def export_sheets(items: Sequence[dict[str, Any]], raters: Sequence[str], out_dir: Path) -> dict[str, int]:
    counts = {r: write_csv(sheet_rows(items, r), out_dir / f"{r}.csv", SHEET_COLUMNS, for_excel=True) for r in raters}
    write_csv(items, out_dir / "key.csv", KEY_COLUMNS)
    return counts


# ── import ────────────────────────────────────────────────────────────────────
def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def check_sheet(rows: Sequence[dict[str, str]], key: dict[str, dict[str, str]], name: str, *,
                allow_incomplete: bool = False) -> tuple[list[dict[str, str]], list[str]]:
    """Valid rating rows and the problems found ("<file>:<line>: ...").
    Line numbers count the header as line 1, as a spreadsheet does."""
    good: list[dict[str, str]] = []
    problems: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    raters = {r.get("rater_id", "").strip() for r in rows} - {""}
    if len(raters) > 1:
        problems.append(f"{name}: more than one rater_id in one sheet ({', '.join(sorted(raters))})")
    for line, row in enumerate(rows, start=2):
        where = f"{name}:{line}"
        rater, item, crit = row.get("rater_id", "").strip(), row.get("item_id", "").strip(), row.get("criterion", "").strip()
        if not rater:
            problems.append(f"{where}: rater_id is empty")
            continue
        if item not in key:
            problems.append(f"{where}: item {item!r} is not in the key")
            continue
        names = rubric_for(key[item]["question_type"]).names
        if crit not in names:
            problems.append(f"{where}: criterion {crit!r} is not in the {key[item]['question_type']} rubric")
            continue
        if (rater, item, crit) in seen:
            problems.append(f"{where}: {item}/{crit} is rated twice")
            continue
        seen.add((rater, item, crit))
        raw = row.get("score", "").strip()
        if not raw:
            if not allow_incomplete:
                problems.append(f"{where}: no score for {item}/{crit}")
            continue
        try:
            score = float(raw)
        except ValueError:
            problems.append(f"{where}: score {raw!r} is not a number")
            continue
        if score != int(score) or not 1 <= score <= 5:
            problems.append(f"{where}: score {raw!r} must be a whole number from 1 to 5")
            continue
        it = key[item]
        good.append({"item_id": item, "question_type": it["question_type"], "question": it["question"],
                     "answer": it["answer"], "rater_id": rater, "criterion": crit, "score": str(int(score)),
                     "comment": row.get("comment", "").strip()})
    if not allow_incomplete and raters:
        rater = next(iter(raters))
        expected = {(item, c) for item, it in key.items() for c in rubric_for(it["question_type"]).names}
        done = {(i, c) for r, i, c in seen if r == rater}
        missing = sorted(expected - done)
        if missing:
            problems.append(f"{name}: {len(missing)} item/criterion rows are missing, e.g. {missing[0][0]}/{missing[0][1]}")
    return good, problems


def inter_rater(rows: Sequence[dict[str, str]]) -> dict[str, Any] | None:
    """Pairwise agreement between raters on the same item and criterion (pooled)."""
    from eval.metrics import agreement_report

    by: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for r in rows:
        by[(r["item_id"], r["criterion"])][r["rater_id"]] = float(r["score"])
    a, b = [], []
    for scores in by.values():
        for r1, r2 in itertools.combinations(sorted(scores), 2):
            a.append(scores[r1])
            b.append(scores[r2])
    return agreement_report(a, b) if len(a) >= 2 else None


# ── command line ──────────────────────────────────────────────────────────────
async def _export(args) -> int:
    sys.path.insert(0, str(ROOT / "apps" / "api"))
    from app.db import SessionLocal, engine

    since = datetime.fromisoformat(args.since) if args.since else None
    try:
        async with SessionLocal() as db:
            items = await collect(db, args.sessions, since)
    finally:
        await engine.dispose()
    if not items:
        print("No answered turns in completed interviews to export.", file=sys.stderr)
        return 1
    out = SHEETS_DIR / args.round
    counts = export_sheets(items, args.raters, out)
    print(f"{len(items)} answers from {len({i['session_id'] for i in items})} interviews.")
    for rater, n in counts.items():
        print(f"  {out / (rater + '.csv')}: {n} rows to score")
    print(f"  {out / 'key.csv'}: the key (keep it; do not give it to raters)")
    return 0


def _import(args) -> int:
    key_path = args.key or SHEETS_DIR / args.round / "key.csv"
    key = {row["item_id"]: row for row in read_csv(key_path)}
    all_rows, problems = [], []
    for path in args.sheets:
        good, bad = check_sheet(read_csv(path), key, path.name, allow_incomplete=args.allow_incomplete)
        all_rows += good
        problems += bad
    if problems:
        print(f"{len(problems)} problem(s); nothing written:", file=sys.stderr)
        for p in problems[:50]:
            print("  " + p, file=sys.stderr)
        return 1
    out = args.out or RATINGS_DIR / f"{args.round}.csv"
    n = write_csv(all_rows, out, RATING_COLUMNS)
    raters = sorted({r["rater_id"] for r in all_rows})
    print(f"{n} ratings from {len(raters)} rater(s) ({', '.join(raters)}) written to {out}")
    agreement = inter_rater(all_rows)
    if agreement:
        print("Agreement between raters (pooled, pairwise): " + ", ".join(f"{k} {v}" for k, v in agreement.items()))
    print("Next: python -m eval.judge_compare")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="write blind rating sheets and the key")
    e.add_argument("--round", required=True, help="a name for this rating round, e.g. wed1")
    e.add_argument("--raters", nargs="+", required=True, help="rater ids, e.g. r1 r2 r3")
    e.add_argument("--sessions", type=int, help="only the N most recent completed interviews")
    e.add_argument("--since", help="only interviews started on or after this date (YYYY-MM-DD)")
    i = sub.add_parser("import", help="check filled sheets and merge them into eval/ratings/")
    i.add_argument("--round", required=True)
    i.add_argument("sheets", nargs="+", type=Path)
    i.add_argument("--key", type=Path, help="default: eval/rating_sheets/<round>/key.csv")
    i.add_argument("--out", type=Path, help="default: eval/ratings/<round>.csv")
    i.add_argument("--allow-incomplete", action="store_true", help="skip blank scores instead of failing")
    args = ap.parse_args(argv)
    return asyncio.run(_export(args)) if args.cmd == "export" else _import(args)


if __name__ == "__main__":
    raise SystemExit(main())
