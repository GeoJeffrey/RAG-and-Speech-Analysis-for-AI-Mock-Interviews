"""Study mode: how participants are spread over the experiment conditions.

    python -m eval.study_status

Reads the API database (DATABASE_URL). For each condition: participants assigned, interviews
started and completed. For the researcher only; participants are never shown their condition.
"""
from __future__ import annotations

import asyncio
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "apps" / "api"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


async def status() -> list[tuple[str, int, int, int]]:
    from sqlalchemy import select

    from app.db import SessionLocal, engine
    from app.models import InterviewSession, StudyAssignment
    from app.services.study import conditions, parse_factors
    from app.settings import get_settings

    try:
        async with SessionLocal() as db:
            assigned = Counter(c for (c,) in (await db.execute(select(StudyAssignment.condition))).all())
            rows = (await db.execute(select(InterviewSession.study_condition, InterviewSession.status)
                                     .where(InterviewSession.study_condition.is_not(None)))).all()
    finally:
        await engine.dispose()
    started = Counter(c for c, _ in rows)
    completed = Counter(c for c, s in rows if s == "completed")
    names = conditions(parse_factors(get_settings().study_factors))
    names += sorted(set(assigned) - set(names))          # conditions from an earlier factor set
    return [(c, assigned[c], started[c], completed[c]) for c in names]


def main() -> int:
    rows = asyncio.run(status())
    print(f"{'condition':<52} {'participants':>12} {'interviews':>10} {'completed':>9}")
    for c, a, s, d in rows:
        print(f"{c:<52} {a:>12} {s:>10} {d:>9}")
    print(f"{'total':<52} {sum(r[1] for r in rows):>12} {sum(r[2] for r in rows):>10} {sum(r[3] for r in rows):>9}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
