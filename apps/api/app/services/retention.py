"""Data retention: answer recordings are deleted after
settings.audio_retention_days. Transcripts, scores and speech signals are
kept; only the audio file goes and the turn's audio_key is cleared.

Runs daily: as an arq cron job in workers/worker.py when Redis is
configured, otherwise in a small loop started by the API (see main.py)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Turn
from ..settings import get_settings
from . import storage as storage_module

log = logging.getLogger(__name__)


async def delete_old_audio(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete stored answer audio older than the retention period.
    Returns how many recordings were deleted."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=get_settings().audio_retention_days)
    turns = (await db.execute(
        select(Turn).where(Turn.audio_key.is_not(None), Turn.answered_at < cutoff)
    )).scalars().all()
    for turn in turns:
        try:
            storage_module.storage.delete(turn.audio_key)
        except ValueError:   # key outside the storage root: nothing of ours to delete
            log.warning("turn %s has an invalid audio key; clearing it", turn.id)
        turn.audio_key = None
    await db.commit()
    if turns:
        log.info("deleted %d answer recording(s) older than %s", len(turns), cutoff.date())
    return len(turns)
