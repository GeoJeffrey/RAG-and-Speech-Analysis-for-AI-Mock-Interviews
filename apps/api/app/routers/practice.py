"""The practice plan: weak skills with their next review, and short focused sessions on one skill."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import Document, InterviewSession, PracticeItem, User
from ..schemas import SessionStartOut
from ..security import current_user, llm_rate_limit
from ..services import interview, practice
from ..settings import get_settings
from .sessions import _turn_out

router = APIRouter(prefix="/practice", tags=["practice"])


@router.get("")
async def get_plan(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    items, completed = await practice.plan(db, user.id)
    names = interview.skill_names()
    return {"items": [practice.as_dict(i, names) for i in items], "completed": completed,
            "intervals_days": list(practice.INTERVALS_DAYS)}


async def _documents(db: AsyncSession, user: User, item: PracticeItem) -> tuple[Document, Document]:
    """The resume and JD of the interview that found the weakness; else the user's latest ready pair."""
    source = await db.get(InterviewSession, item.source_session_id) if item.source_session_id else None
    resume = await db.get(Document, source.resume_id) if source and source.resume_id else None
    jd = await db.get(Document, source.jd_id) if source and source.jd_id else None

    async def latest(kind: str) -> Document | None:
        return await db.scalar(select(Document).where(Document.user_id == user.id, Document.kind == kind,
                                                      Document.status == "ready")
                               .order_by(Document.created_at.desc()).limit(1))

    resume = resume if resume and resume.status == "ready" else await latest("resume")
    jd = jd if jd and jd.status == "ready" else await latest("jd")
    if resume is None or jd is None:
        raise HTTPException(409, "Add a resume and a job description first: practice questions are written for them.")
    return resume, jd


@router.post("/{skill}/start", response_model=SessionStartOut, status_code=201)
async def start_practice(skill: str, user: User = Depends(llm_rate_limit),
                         db: AsyncSession = Depends(get_db)) -> SessionStartOut:
    """A short focused session (3 questions) on one skill of the plan."""
    item = await db.scalar(select(PracticeItem).where(PracticeItem.user_id == user.id, PracticeItem.skill == skill,
                                                      PracticeItem.completed_at.is_(None)))
    if item is None:
        raise HTTPException(404, "That skill is not on your practice plan.")
    settings = get_settings()
    if settings.study_mode and user.study_consent_version != settings.consent_version:
        raise HTTPException(403, "consent_required")
    resume, jd = await _documents(db, user, item)
    behavioural = interview.categories().get(skill) == "behavioural"
    name = interview.skill_names().get(skill, skill)
    session, first = await interview.start_session(
        db, user_id=user.id, resume=resume, jd=jd, round_type="hr" if behavioural else "technical",
        max_questions=practice.PRACTICE_QUESTIONS, role_title=f"Practice: {name}", policy=practice.FOCUSED,
        focus_skill=skill, focus_mastery=item.mastery,
    )
    item.last_session_id = session.id
    await db.commit()
    return SessionStartOut(session_id=session.id, skill_gap=session.skill_gap or {}, first_turn=_turn_out(first))
