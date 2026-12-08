"""Voice emotion estimates of a session's spoken answers (VOICE_EMOTION=1).

An experimental signal, not a score. Answers 404 while VOICE_EMOTION=0."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import Turn, TurnEmotion, User
from ..security import current_user
from ..settings import get_settings
from .sessions import owned_session

router = APIRouter(prefix="/sessions", tags=["emotion"])

NOTE = ("Experimental signal, not a score. Estimated from the sound of your voice by a model trained on actors; "
        "it is often wrong with accents, background noise and ordinary interview speech, and it is not part of "
        "your score.")


@router.get("/{session_id}/emotion")
async def session_emotion(session_id: uuid.UUID, user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)) -> dict:
    if not get_settings().voice_emotion:
        raise HTTPException(404, "The voice emotion estimate is switched off (VOICE_EMOTION=0).")
    session = await owned_session(db, user, session_id)
    rows = (await db.execute(select(Turn.seq, TurnEmotion).join(TurnEmotion, TurnEmotion.turn_id == Turn.id)
                             .where(Turn.session_id == session.id).order_by(Turn.seq))).all()
    return {"note": NOTE, "turns": [{"seq": seq, "label": e.label, "indicator": e.indicator,
                                     "indicator_probs": e.indicator_probs, "probs": e.probs,
                                     "analysed_s": e.analysed_s} for seq, e in rows]}
