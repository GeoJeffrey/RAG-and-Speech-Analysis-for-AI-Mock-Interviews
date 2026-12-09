"""Coding round: run code in the sandbox and review it (core/coding).

Candidate code only ever runs in a separate process or container
(core/coding/sandbox.py); this module starts it from a worker thread.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from core.coding import problems, review, sandbox

from ..models import CodingAttempt
from .llm import get_llm

log = logging.getLogger(__name__)
_slots = asyncio.Semaphore(2)     # at most two sandboxes at once on this machine


async def run_code(language: str, code: str, problem: dict[str, Any], tests: list[dict[str, Any]]) -> dict[str, Any]:
    async with _slots:
        result = await asyncio.to_thread(sandbox.run, language, code, problem["function"][language], tests,
                                         compare=problem.get("compare", "exact"))
    return result.as_dict()


def visible_cases(run: dict[str, Any], tests: list[dict[str, Any]], n_visible: int) -> list[dict[str, Any]]:
    """Examples show their input, expected and actual output; hidden tests only pass or fail, and why."""
    out = []
    for case in run["cases"]:
        i = case["i"]
        if i < n_visible:
            out.append({**case, "hidden": False, "args": tests[i]["args"], "expected": tests[i]["expected"]})
        else:
            error = case.get("error")
            out.append({"i": i, "ok": case["ok"], "hidden": True, "ms": case.get("ms"),
                        "error": error if error else (None if case["ok"] else "Wrong answer.")})
    return out


async def review_attempt(db: AsyncSession, attempt_id: Any) -> None:
    """Background job: the interviewer model's feedback and the coding rubric score."""
    attempt = await db.get(CodingAttempt, uuid.UUID(str(attempt_id)))
    if attempt is None or attempt.status != "reviewing":
        return
    problem = problems.get_problem(attempt.problem_id)
    run = (attempt.results or {}).get("run") or {}
    if problem is None or not run:
        attempt.status = "review_failed"
        await db.commit()
        return
    try:
        parsed, result = await get_llm().chat_json(
            "judge", review.review_messages(problem, attempt.language, attempt.code or "", run), review.Review,
            max_tokens=700)
        attempt.review = parsed.model_dump()
        attempt.review_model = result.model
        attempt.scores = review.score(run["passed"], run["total"], parsed)
        attempt.status = "reviewed"
    except Exception as exc:   # the model failed: keep the test result, say the review is missing
        log.warning("coding review failed for %s: %s", attempt_id, exc)
        attempt.scores = review.score(run["passed"], run["total"], None)
        attempt.status = "review_failed"
    attempt.review_prompt_version = review.REVIEW_VERSION
    await db.commit()
