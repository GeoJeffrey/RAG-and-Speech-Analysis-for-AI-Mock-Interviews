from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import User
from ..security import current_user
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
