"""Study mode: balanced assignment of experiment conditions across participants.

The study crosses some of the per-session experiment switches (STUDY_FACTORS,
default question_source x retrieval_mode = 4 conditions). Each participant is
assigned one condition at their first interview and keeps it for every
interview (between-subjects). The next participant gets the least-used
condition; ties are broken by a shuffled order for each block of conditions,
so the assignment stays balanced (also after a withdrawal) but cannot be
predicted from the sign-up order. Participants are not told their condition.
"""
from __future__ import annotations

import itertools
import random
from collections import Counter
from typing import Mapping, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import StudyAssignment, User

LEVELS: dict[str, tuple[str, ...]] = {
    "question_source": ("generated", "bank"),
    "retrieval_mode": ("hybrid", "none"),
    "judge_mode": ("rubric", "plain"),
    "policy": ("adaptive", "fixed"),
}
SEED = "interview-study"


def parse_factors(text: str) -> list[str]:
    factors = [f.strip() for f in text.split(",") if f.strip()]
    unknown = [f for f in factors if f not in LEVELS]
    if unknown or not factors:
        raise ValueError(f"STUDY_FACTORS must name some of {sorted(LEVELS)}, got {text!r}")
    return factors


def conditions(factors: Sequence[str]) -> list[str]:
    """Every combination, as 'factor=level;factor=level' strings in a fixed order."""
    return [";".join(f"{f}={lvl}" for f, lvl in zip(factors, combo))
            for combo in itertools.product(*(LEVELS[f] for f in factors))]


def as_switches(condition: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in condition.split(";") if part)


def next_condition(counts: Mapping[str, int], all_conditions: Sequence[str], seed: str = SEED) -> str:
    """The least-used condition; ties broken by this block's shuffled order."""
    total = sum(counts.get(c, 0) for c in all_conditions)
    order = list(all_conditions)
    random.Random(f"{seed}:{total // len(order)}").shuffle(order)
    fewest = min(counts.get(c, 0) for c in all_conditions)
    return next(c for c in order if counts.get(c, 0) == fewest)


async def assignment_for(db: AsyncSession, user: User, factors: Sequence[str]) -> str:
    """The participant's condition, assigning one on their first interview."""
    existing = await db.get(StudyAssignment, user.id)
    if existing is not None:
        return existing.condition
    all_conditions = conditions(factors)
    rows = (await db.execute(select(StudyAssignment.condition, func.count())
                             .group_by(StudyAssignment.condition))).all()
    counts = Counter({c: n for c, n in rows})
    chosen = next_condition(counts, all_conditions)
    db.add(StudyAssignment(user_id=user.id, condition=chosen))
    await db.flush()
    return chosen
