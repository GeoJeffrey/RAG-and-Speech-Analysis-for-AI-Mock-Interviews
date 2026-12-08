"""Voice emotion estimate per spoken answer (VOICE_EMOTION=1; core/speech/emotion.py).

Runs as a background job after the answer is stored, in a worker thread, so it
never slows the interview. The result is an experimental signal shown on the
report, never a score: it is not passed to the judge, the skill model, the
overall score or the research tables, and is stored in turn_emotions only.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Turn, TurnEmotion
from ..settings import get_settings
from .storage import storage

log = logging.getLogger(__name__)


async def after_answer(turn_id: int, background: BackgroundTasks | None = None) -> None:
    """Queue the estimate for an answered turn; nothing happens while VOICE_EMOTION=0."""
    if not get_settings().voice_emotion:
        return
    from ..jobs import enqueue

    await enqueue("estimate_emotion", turn_id, background=background)


def _estimate(path: str) -> dict[str, Any] | None:
    from core.speech.emotion import MODEL_FILE, REPO, estimate_file

    est = estimate_file(path)
    return None if est is None else {**est.as_dict(), "model": f"{REPO}/{MODEL_FILE}"}


async def estimate_turn(db: AsyncSession, turn_id: int) -> None:
    turn = await db.get(Turn, turn_id)
    if turn is None or not turn.audio_key or await db.get(TurnEmotion, turn_id) is not None:
        return
    path = storage.path(turn.audio_key)
    if not path.exists():
        return
    result = await asyncio.to_thread(_estimate, str(path))
    if result is None:          # too short to say anything
        return
    db.add(TurnEmotion(turn_id=turn_id, label=result["label"], indicator=result["indicator"],
                       probs=result["probs"], indicator_probs=result["indicator_probs"],
                       analysed_s=result["analysed_s"], model=result["model"]))
    await db.commit()
