"""The practice plan: weak skills from finished interviews, reviewed with spaced repetition.

- After a full interview, every skill estimated below WEAK_BELOW (with at least one
  scored answer) goes on the plan, due for its first review in 1 day.
- A review is a short focused session on that one skill (policy "focused", 3
  questions). If the skill's estimate at the end reaches PASS_AT, the next review
  comes after the next interval (1 -> 3 -> 7 -> 14 days); passing the 14-day review
  completes the item. Otherwise it starts again at 1 day.
- A skill that is weak again in a later full interview goes back to the 1-day review.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import InterviewSession, PracticeItem

INTERVALS_DAYS = (1, 3, 7, 14)
WEAK_BELOW = 0.5
PASS_AT = 0.6
FOCUSED = "focused"            # sessions.policy of a practice session
PRACTICE_QUESTIONS = 3


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime) -> datetime:
    """SQLite gives naive datetimes back; they are UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def weak_skills(skill_state: dict[str, Any] | None) -> list[tuple[str, float]]:
    """(skill, mastery) of every observed skill below WEAK_BELOW, weakest first."""
    out = [(k, float(v["mastery"])) for k, v in (skill_state or {}).items()
           if v.get("observations") and float(v.get("mastery", 1.0)) < WEAK_BELOW]
    return sorted(out, key=lambda kv: (kv[1], kv[0]))


def review_outcome(stage: int, mastery: float, now: datetime) -> tuple[int, datetime | None]:
    """The stage and due date after a review: the next interval on a pass, 1 day on a fail.
    due None = the 14-day review was passed: the item is complete."""
    if mastery >= PASS_AT:
        nxt = stage + 1
        if nxt >= len(INTERVALS_DAYS):
            return nxt, None
        return nxt, now + timedelta(days=INTERVALS_DAYS[nxt])
    return 0, now + timedelta(days=INTERVALS_DAYS[0])


def focus_skill(session: InterviewSession) -> str | None:
    """The one skill a practice session is about."""
    if session.policy != FOCUSED:
        return None
    return next(iter(session.skill_state or {}), None)


async def after_session(db: AsyncSession, session: InterviewSession, now: datetime | None = None) -> None:
    """Update the plan when a session's report is built (the caller commits)."""
    now = now or utcnow()
    state = session.skill_state or {}
    if session.policy == FOCUSED:
        item = await db.scalar(select(PracticeItem).where(PracticeItem.user_id == session.user_id,
                                                          PracticeItem.last_session_id == session.id))
        skill = focus_skill(session)
        est = state.get(skill or "", {})
        if item is None or not est.get("observations"):
            return   # nothing was scored: the schedule stays as it was
        item.mastery = float(est["mastery"])
        item.reviews += 1
        item.stage, due = review_outcome(item.stage, item.mastery, now)
        if due is None:
            item.completed_at = now
        else:
            item.due_at = due
        return
    for skill, mastery in weak_skills(state):
        item = await db.scalar(select(PracticeItem).where(PracticeItem.user_id == session.user_id,
                                                          PracticeItem.skill == skill))
        first_review = now + timedelta(days=INTERVALS_DAYS[0])
        if item is None:
            db.add(PracticeItem(user_id=session.user_id, skill=skill, stage=0, due_at=first_review, mastery=mastery,
                                reviews=0, source_session_id=session.id, created_at=now))
            continue
        item.mastery, item.source_session_id, item.stage = mastery, session.id, 0
        if item.completed_at is not None:
            item.completed_at, item.due_at = None, first_review
        else:
            item.due_at = min(aware(item.due_at), first_review)


def as_dict(item: PracticeItem, names: dict[str, str], now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    due_at = aware(item.due_at)
    return {
        "skill": item.skill, "name": names.get(item.skill, item.skill.replace("_", " ").capitalize()),
        "review": min(item.stage, len(INTERVALS_DAYS) - 1) + 1, "reviews_total": len(INTERVALS_DAYS),
        "interval_days": INTERVALS_DAYS[min(item.stage, len(INTERVALS_DAYS) - 1)],
        "due_at": due_at.isoformat(), "due": due_at <= now, "mastery": item.mastery, "reviews_done": item.reviews,
        "source_session_id": str(item.source_session_id) if item.source_session_id else None,
    }


async def plan(db: AsyncSession, user_id: uuid.UUID) -> tuple[list[PracticeItem], int]:
    """Open items, soonest due first, and how many are complete."""
    items = (await db.execute(select(PracticeItem).where(PracticeItem.user_id == user_id))).scalars().all()
    open_items = sorted((i for i in items if i.completed_at is None), key=lambda i: (aware(i.due_at), i.skill))
    return open_items, sum(1 for i in items if i.completed_at is not None)
