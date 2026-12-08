"""Coding round (CODING_ROUND=1): problems, runs, submissions and the AI review.

Every route answers 404 while CODING_ROUND is off, so the feature is invisible by default.
"""
from __future__ import annotations

import random
import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.coding import problems, sandbox

from ..db import get_db
from ..jobs import enqueue
from ..models import CodingAttempt, User, utcnow
from ..security import current_user, limiter
from ..services import coding
from ..settings import get_settings

Language = Literal["python", "javascript"]


def coding_enabled() -> None:
    if not get_settings().coding_round:
        raise HTTPException(404, "The coding round is switched off (CODING_ROUND=0).")


router = APIRouter(prefix="/coding", tags=["coding"], dependencies=[Depends(coding_enabled)])


class StartIn(BaseModel):
    problem_id: str | None = None
    difficulty: Literal["easy", "medium", "hard"] | None = None


class CodeIn(BaseModel):
    language: Language = "python"
    code: str = Field(max_length=sandbox.MAX_CODE_CHARS)


class SubmitIn(CodeIn):
    elapsed_s: int | None = Field(default=None, ge=0, le=6 * 3600)


def _out(a: CodingAttempt) -> dict:
    p = problems.get_problem(a.problem_id)
    return {"id": str(a.id), "problem": problems.public(p) if p else None, "language": a.language, "code": a.code,
            "status": a.status, "sandbox": a.sandbox, "run_status": a.run_status, "tests_passed": a.tests_passed,
            "tests_total": a.tests_total, "cases": (a.results or {}).get("cases"), "message": (a.results or {}).get("message"),
            "review": a.review, "scores": a.scores, "elapsed_s": a.elapsed_s,
            "started_at": a.started_at.isoformat(), "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None}


async def _owned(db: AsyncSession, user: User, attempt_id: uuid.UUID) -> CodingAttempt:
    a = await db.get(CodingAttempt, attempt_id)
    if a is None or a.user_id != user.id:
        raise HTTPException(404, "Coding attempt not found.")
    return a


@router.get("/config")
async def config(_: User = Depends(current_user)) -> dict:
    mode = sandbox.backend()
    return {"enabled": True, "sandbox": mode, "languages": list(sandbox.LANGUAGES),
            "sandbox_note": None if mode == "docker" else
            "Docker is not available, so code runs in a limited local process (5 s, 128 MB). That is not a "
            "security boundary: fine for your own practice, not for untrusted users."}


@router.get("/problems")
async def list_problems(_: User = Depends(current_user)) -> list[dict]:
    return [{k: p[k] for k in ("id", "title", "difficulty", "topic", "minutes")} for p in problems.load_problems().values()]


@router.post("/attempts", status_code=201)
async def start(body: StartIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    pool = problems.load_problems()
    if body.problem_id:
        if body.problem_id not in pool:
            raise HTTPException(404, "No such problem.")
        pid = body.problem_id
    else:
        ids = [p["id"] for p in pool.values() if body.difficulty in (None, p["difficulty"])]
        pid = random.choice(ids)
    a = CodingAttempt(user_id=user.id, problem_id=pid, language="python", code=pool[pid]["starter"]["python"])
    db.add(a)
    await db.commit()
    return _out(a)


@router.get("/attempts")
async def list_attempts(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(CodingAttempt).where(CodingAttempt.user_id == user.id)
                             .order_by(CodingAttempt.started_at.desc()))).scalars().all()
    return [_out(a) for a in rows]


@router.get("/attempts/{attempt_id}")
async def get_attempt(attempt_id: uuid.UUID, user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return _out(await _owned(db, user, attempt_id))


@router.post("/attempts/{attempt_id}/run")
async def run(attempt_id: uuid.UUID, body: CodeIn, user: User = Depends(current_user),
              db: AsyncSession = Depends(get_db)) -> dict:
    """Run on the two visible examples only (nothing is scored)."""
    limiter.check(f"code:{user.id}", get_settings().coding_runs_per_minute)
    a = await _owned(db, user, attempt_id)
    if a.status != "open":
        raise HTTPException(409, "This attempt is already submitted.")
    p = problems.get_problem(a.problem_id)
    tests = list(p["examples"])
    result = await coding.run_code(body.language, body.code, p, tests)
    a.language, a.code = body.language, body.code
    await db.commit()
    return {**{k: result[k] for k in ("status", "sandbox", "passed", "total", "runtime_ms", "message")},
            "cases": coding.visible_cases(result, tests, len(tests))}


@router.post("/attempts/{attempt_id}/submit")
async def submit(attempt_id: uuid.UUID, body: SubmitIn, background: BackgroundTasks,
                 user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> dict:
    """Run every test (examples and hidden), store the result, then review it in the background."""
    limiter.check(f"code:{user.id}", get_settings().coding_runs_per_minute)
    limiter.check(f"llm:{user.id}", get_settings().llm_rate_per_minute)
    a = await _owned(db, user, attempt_id)
    if a.status != "open":
        raise HTTPException(409, "This attempt is already submitted.")
    p = problems.get_problem(a.problem_id)
    tests = problems.all_tests(p)
    result = await coding.run_code(body.language, body.code, p, tests)
    a.language, a.code, a.elapsed_s = body.language, body.code, body.elapsed_s
    a.sandbox, a.run_status = result["sandbox"], result["status"]
    a.tests_passed, a.tests_total = result["passed"], result["total"]
    a.results = {"run": result, "cases": coding.visible_cases(result, tests, len(p["examples"])),
                 "message": result["message"]}
    a.status, a.submitted_at = "reviewing", utcnow()
    await db.commit()
    await enqueue("review_coding_attempt", str(a.id), background=background)
    return _out(a)
