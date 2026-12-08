from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import CodingAttempt, Document, InterviewSession, Turn, User
from ..schemas import MeOut, MeUpdate
from ..security import current_user
from ..services.storage import storage
from ..settings import get_settings

router = APIRouter(prefix="/me", tags=["me"])


def _out(user: User) -> MeOut:
    return MeOut(id=user.id, email=user.email, name=user.name, target_role=user.target_role, level=user.level,
                 study_consent_version=user.study_consent_version)


@router.get("", response_model=MeOut)
async def me(user: User = Depends(current_user)) -> MeOut:
    return _out(user)


@router.patch("", response_model=MeOut)
async def update_me(body: MeUpdate, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> MeOut:
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(user, field, value)
    await db.commit()
    return _out(user)


@router.get("/data")
async def export_my_data(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    """Everything stored about the user, as JSON (data portability)."""
    docs = (await db.execute(select(Document).where(Document.user_id == user.id))).scalars().all()
    sessions = (await db.execute(select(InterviewSession).where(InterviewSession.user_id == user.id))).scalars().all()
    turns = (await db.execute(select(Turn).where(Turn.session_id.in_([s.id for s in sessions])))).scalars().all() if sessions else []
    coding = (await db.execute(select(CodingAttempt).where(CodingAttempt.user_id == user.id))).scalars().all()
    return {
        "profile": _out(user).model_dump(mode="json"),
        "documents": [{"id": str(d.id), "kind": d.kind, "filename": d.filename, "text": d.markdown} for d in docs],
        "sessions": [{"id": str(s.id), "role_title": s.role_title, "round_type": s.round_type, "report": s.report,
                      "started_at": s.started_at.isoformat()} for s in sessions],
        "answers": [{"session_id": str(t.session_id), "question": t.question_text, "answer": t.answer_text,
                     "overall": t.overall} for t in turns],
        "coding_attempts": [{"problem_id": c.problem_id, "language": c.language, "code": c.code,
                             "tests_passed": c.tests_passed, "tests_total": c.tests_total, "review": c.review,
                             "scores": c.scores} for c in coding],
    }


@router.delete("/data", status_code=204)
async def delete_my_data(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> Response:
    """Delete the account, every row that belongs to it (cascade) and all stored files."""
    demo = get_settings().demo_email
    if demo and user.email == demo.lower():
        raise HTTPException(403, "The shared demo account cannot be deleted. Create your own account to try this.")
    storage.delete_prefix(str(user.id))
    await db.delete(user)
    await db.commit()
    return Response(status_code=204)
