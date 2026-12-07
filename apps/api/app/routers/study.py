"""Research study: the consent text and the participant's consent.

With STUDY_MODE on, a participant must accept the current consent text
(data/consent.md, version CONSENT_VERSION) before starting an interview; the
accepted version and the time are stored on the user. Withdrawal is the
existing "delete account and data" in Settings, which removes everything.
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import User
from ..schemas import ConsentIn, StudyOut
from ..security import current_user
from ..settings import get_settings

router = APIRouter(prefix="/study", tags=["study"])
CONSENT_FILE = Path(__file__).resolve().parents[4] / "data" / "consent.md"


@lru_cache(maxsize=1)
def consent_text() -> str:
    return CONSENT_FILE.read_text(encoding="utf-8")


def _out(user: User) -> StudyOut:
    s = get_settings()
    return StudyOut(enabled=s.study_mode, consent_version=s.consent_version, consent_text=consent_text(),
                    consented=user.study_consent_version == s.consent_version)


@router.get("", response_model=StudyOut)
async def study(user: User = Depends(current_user)) -> StudyOut:
    return _out(user)


@router.post("/consent", response_model=StudyOut)
async def give_consent(body: ConsentIn, user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)) -> StudyOut:
    if not body.agree:
        raise HTTPException(400, "Consent was not given.")
    if body.version != get_settings().consent_version:
        raise HTTPException(409, "The consent text has changed; please read it again.")
    user.study_consent_version = body.version
    user.study_consent_at = datetime.now(timezone.utc)
    await db.commit()
    return _out(user)
