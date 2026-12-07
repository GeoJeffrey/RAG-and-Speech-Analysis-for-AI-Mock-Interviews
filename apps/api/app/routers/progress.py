from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import InterviewSession, SkillSnapshot, User
from ..security import current_user
from ..services.interview import skill_names

router = APIRouter(prefix="/progress", tags=["progress"])


@router.get("")
async def progress(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    """Per-skill trend across sessions plus a recommended next session."""
    snaps = (await db.execute(select(SkillSnapshot).where(SkillSnapshot.user_id == user.id)
                              .order_by(SkillSnapshot.created_at))).scalars().all()
    sessions = (await db.execute(select(InterviewSession).where(InterviewSession.user_id == user.id,
                                                                InterviewSession.status == "completed")
                                 .order_by(InterviewSession.started_at))).scalars().all()

    trend: dict[str, list[dict]] = defaultdict(list)
    for s in snaps:
        trend[s.skill].append({"at": s.created_at.isoformat(), "mastery": round(s.mastery, 3),
                               "sd": round(s.variance ** 0.5, 3)})
    latest = {k: v[-1] for k, v in trend.items()}
    # Weak = low mastery; worth practising = weak and measured at least twice.
    weakest = sorted(latest.items(), key=lambda kv: kv[1]["mastery"])[:3]

    return {
        "sessions": [{"id": str(s.id), "at": s.started_at.isoformat(), "overall": s.overall_score,
                      "round_type": s.round_type} for s in sessions],
        "skills": [{"id": k, "name": skill_names().get(k, k), "history": v} for k, v in trend.items()],
        "recommendation": {
            "focus_skills": [{"id": k, "name": skill_names().get(k, k), "mastery": v["mastery"]} for k, v in weakest],
            "round_type": "technical" if weakest else "mixed",
            "note": "Next session concentrates on your lowest-rated skills." if weakest
                    else "Do a first mixed interview to get a baseline.",
        },
    }
