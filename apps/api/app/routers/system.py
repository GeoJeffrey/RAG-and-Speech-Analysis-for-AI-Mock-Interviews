from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import InterviewSession, ModelCall, User
from ..security import current_user
from ..services import tracing
from ..services.llm import get_llm

router = APIRouter(tags=["system"])


@router.get("/health")
async def health(db: AsyncSession = Depends(get_db)) -> dict:
    await db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/models")
async def models(_: User = Depends(current_user)) -> dict:
    """Which model serves each role right now (local or API), for the settings page."""
    return get_llm().config.describe()


@router.get("/models/usage")
async def model_usage(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    """Your model usage so far: tokens and cost across every interview and document."""
    calls = (await db.execute(select(ModelCall).where(ModelCall.user_id == user.id))).scalars().all()
    sessions = await db.scalar(select(func.count()).select_from(InterviewSession).where(InterviewSession.user_id == user.id))
    return {**tracing.usage_summary(list(calls), get_llm().config.usd_to_inr), "sessions": sessions or 0}
