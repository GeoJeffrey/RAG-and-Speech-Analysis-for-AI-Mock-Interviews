"""The coding question inside a live interview (core/coding/live.py has the pure parts).

State machine, kept on the session (`coding_stage`) and the attempt (`status`):

    pending --(after N spoken questions)--> active --(time up / I'm done / left)--> review | done
    review: the interviewer has spoken the review and asked at most one follow-up; its answer ends the stage.

The server owns the clock: `deadline_at` is set once, when the problem is shown, and everything (the countdown
in the browser, the spoken time checks, the automatic submit) is derived from it, so a page refresh or a lost
connection changes nothing. Candidate code only ever runs in core/coding/sandbox.py, never in this process.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.coding import live as clive
from core.coding import problems, review as creview, sandbox
from core.interviewer import qgen
from core.interviewer.personas import persona_for
from core.llm import LLMError
from core.llm.prompts import (
    CODING_CLARIFY_SYSTEM, CODING_CLARIFY_USER, CODING_HINT_LEVELS, CODING_HINT_SYSTEM, CODING_HINT_USER,
)

from ..models import CodingAttempt, InterviewSession, User
from ..settings import get_settings
from . import coding as coding_runs
from .llm import get_llm

log = logging.getLogger(__name__)
REVIEW_WAIT_S = 45   # how long the candidate waits for the spoken review
ROUNDS_WITH_CODING = ("technical", "mixed", "panel")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; they are all UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def enabled_for(round_type: str, wanted: bool) -> bool:
    """Whether a new session should include the coding question: asked for, a round that has one, the feature
    not switched off, and never in study mode (the study must stay comparable)."""
    s = get_settings()
    return bool(wanted and round_type in ROUNDS_WITH_CODING and s.coding_round and not s.study_mode)


def when(round_type: str, max_questions: int) -> int:
    """After how many spoken main questions the coding problem comes in (core/coding/live.py)."""
    n = clive.coding_after(round_type, max_questions)
    return n + 1 if round_type == "technical" and max_questions >= 6 and n == 2 else n


def due(session: InterviewSession, main_answered: int) -> bool:
    return session.coding_stage == "pending" and main_answered >= (session.coding_after or 2)


def persona_id(session: InterviewSession) -> str | None:
    p = persona_for(session.round_type, "technical")   # panel: the technical lead asks it
    return p.id if p else None


def live(attempt: CodingAttempt) -> dict[str, Any]:
    return dict(attempt.live or {})


async def _set_live(db: AsyncSession, attempt: CodingAttempt, **changes: Any) -> None:
    data = live(attempt)
    data.update(changes)
    attempt.live = data          # a new dict: SQLAlchemy does not see in-place JSON edits
    await db.flush()


def timing(attempt: CodingAttempt, now: datetime | None = None) -> clive.Timing:
    limit = int(attempt.time_limit_s or 0)
    deadline = aware(attempt.deadline_at)
    now = now or utcnow()
    elapsed = limit - (deadline - now).total_seconds() if deadline else 0.0
    return clive.Timing(limit_s=limit, elapsed_s=max(0.0, elapsed))


# ── starting ────────────────────────────────────────────────────────────────
async def recent_problem_ids(db: AsyncSession, session: InterviewSession, sessions: int = 3) -> list[str]:
    last = (select(InterviewSession.id).where(InterviewSession.user_id == session.user_id,
                                              InterviewSession.id != session.id)
            .order_by(InterviewSession.started_at.desc()).limit(sessions))
    rows = await db.execute(select(CodingAttempt.problem_id).where(CodingAttempt.session_id.in_(last)))
    return list(rows.scalars().all())


async def start(db: AsyncSession, session: InterviewSession, user: User | None, skill_text: str,
                resume_text: str) -> CodingAttempt:
    """Pick the problem, start the clock and show it: stage pending -> active."""
    s = get_settings()
    level = clive.level_for(user.level if user else None, resume_text)
    pool = problems.load_problems()
    problem = clive.pick_problem(pool, level=level, skill_text=skill_text,
                                 recent_ids=await recent_problem_ids(db, session), seed=str(session.id))
    minutes = {"easy": s.coding_minutes_easy, "medium": s.coding_minutes_medium, "hard": s.coding_minutes_hard}
    limit = clive.time_limit_s(problem["difficulty"], minutes, s.coding_time_limit_s)
    language = session.coding_language if session.coding_language in problem["starter"] else "python"
    now = utcnow()
    attempt = CodingAttempt(
        user_id=session.user_id, session_id=session.id, problem_id=problem["id"], language=language,
        code=problem["starter"][language], time_limit_s=limit, deadline_at=now + timedelta(seconds=limit),
        last_activity_at=now, live={"checks_sent": [], "hints": [], "clarifications": [], "think_aloud": [],
                                    "level": level, "persona": persona_id(session)},
    )
    db.add(attempt)
    session.coding_stage = "active"
    await db.flush()
    return attempt


async def current(db: AsyncSession, session: InterviewSession) -> CodingAttempt | None:
    return (await db.execute(select(CodingAttempt).where(CodingAttempt.session_id == session.id)
                             .order_by(CodingAttempt.started_at.desc()))).scalars().first()


def snapshot(attempt: CodingAttempt, session: InterviewSession) -> dict[str, Any]:
    """Everything the browser needs to draw the problem, the editor and the clock."""
    problem = problems.get_problem(attempt.problem_id) or {}
    t = timing(attempt)
    mode = sandbox.backend()
    return {
        "attempt_id": str(attempt.id), "stage": session.coding_stage, "status": attempt.status,
        "problem": problems.public(problem) if problem else None, "language": attempt.language,
        "languages": list(sandbox.LANGUAGES), "code": attempt.code or "",
        "limit_s": t.limit_s, "remaining_s": t.remaining_s,
        "deadline_ms": int(aware(attempt.deadline_at).timestamp() * 1000) if attempt.deadline_at else None,
        "server_now_ms": int(utcnow().timestamp() * 1000),
        "hints_used": attempt.hints_used or 0, "max_hints": clive.MAX_HINTS,
        "sandbox": mode,
        "sandbox_note": None if mode == "docker" else
        "Docker is not running, so your code runs in a limited local process (5 s, 128 MB), not a Docker container.",
        "persona": live(attempt).get("persona"),
    }


# ── what the candidate does while the problem is open ───────────────────────
async def touch(db: AsyncSession, attempt: CodingAttempt) -> None:
    attempt.last_activity_at = utcnow()
    await db.flush()


async def save_code(db: AsyncSession, attempt: CodingAttempt, code: str, language: str | None = None) -> None:
    """Autosave (also on leaving the room). Counts as activity only when the code really changed."""
    if attempt.status != "open":
        return
    code = code[: sandbox.MAX_CODE_CHARS]
    if code != (attempt.code or ""):
        attempt.last_activity_at = utcnow()
    attempt.code = code
    if language in sandbox.LANGUAGES and language != attempt.language:
        attempt.language = language
    await db.flush()


async def run_examples(db: AsyncSession, attempt: CodingAttempt, code: str, language: str) -> dict[str, Any]:
    """Run on the visible examples only; nothing is scored."""
    problem = problems.get_problem(attempt.problem_id)
    tests = list(problem["examples"])
    await save_code(db, attempt, code, language)
    result = await coding_runs.run_code(attempt.language, attempt.code or "", problem, tests)
    await touch(db, attempt)
    return {**{k: result[k] for k in ("status", "sandbox", "passed", "total", "runtime_ms", "message")},
            "cases": coding_runs.visible_cases(result, tests, len(tests))}


def _examples_text(problem: dict[str, Any]) -> str:
    return "\n".join(f"- input {ex['args']} -> output {ex['expected']}" for ex in problem["examples"])


async def clarify(db: AsyncSession, attempt: CodingAttempt, question: str) -> str:
    """A short answer about the problem only. Checked for code and for giving the algorithm away; one retry with the
    reason, then a safe canned reply. Never raises: a model that is down gets the canned reply too."""
    problem = problems.get_problem(attempt.problem_id)
    messages = [
        {"role": "system", "content": CODING_CLARIFY_SYSTEM},
        {"role": "user", "content": CODING_CLARIFY_USER.format(
            title=problem["title"], statement=problem["statement"].strip(), examples=_examples_text(problem),
            question=question[:500])},
    ]
    reply = ""
    for attempt_no in (1, 2):
        try:
            text, _ = await _plain(messages)
        except LLMError as exc:
            log.warning("clarifying answer failed: %s", exc)
            break
        candidate = clive.clean_reply(text)
        problem_with = clive.leaks_solution(candidate, problem)
        if candidate and problem_with is None:
            reply = candidate
            break
        log.info("clarifying answer rejected (%s): %r", problem_with, candidate)
        messages = messages + [{"role": "assistant", "content": text},
                               {"role": "user", "content": f"That reply was rejected because {problem_with}. "
                                                           "Answer again using only the problem statement."}]
    reply = reply or ("I can only clarify what the problem says. Make a sensible assumption, say it aloud, "
                      "and ask for a hint if you are stuck.")
    data = live(attempt)
    await _set_live(db, attempt, clarifications=[*data.get("clarifications", []), {"q": question[:500], "a": reply}])
    await touch(db, attempt)
    return reply


async def _plain(messages: list[dict[str, str]]) -> tuple[str, Any]:
    """One plain-text reply from the interviewer model."""
    text = ""
    async for piece in get_llm().chat_stream("chat", messages, max_tokens=160):
        text += piece
    return text, None


async def hint(db: AsyncSession, attempt: CodingAttempt) -> tuple[str, bool]:
    """(spoken text, given): the next nudge, or the limit message after two hints. A hint never contains code."""
    if (attempt.hints_used or 0) >= clive.MAX_HINTS:
        return clive.HINT_LIMIT_TEXT, False
    problem = problems.get_problem(attempt.problem_id)
    number = (attempt.hints_used or 0) + 1
    data = live(attempt)
    messages = [
        {"role": "system", "content": CODING_HINT_SYSTEM.format(number=number, level=CODING_HINT_LEVELS[number])},
        {"role": "user", "content": CODING_HINT_USER.format(
            title=problem["title"], statement=problem["statement"].strip(), code=(attempt.code or "")[:2000],
            earlier="; ".join(h["text"] for h in data.get("hints", [])) or "none")},
    ]
    text = ""
    for _ in (1, 2):
        try:
            raw, _ = await _plain(messages)
        except LLMError as exc:
            log.warning("hint failed: %s", exc)
            break
        candidate = clive.clean_reply(raw, max_words=45)
        why = clive.hint_has_code(candidate)
        if candidate and why is None:
            text = candidate
            break
        messages = messages + [{"role": "assistant", "content": raw},
                               {"role": "user", "content": f"That hint was rejected because {why or 'it was empty'}. "
                                                           "Give a hint in plain words, with no code."}]
    text = text or ("Think about what the slowest part of the simple approach is, and what you could remember "
                    "to avoid repeating it." if number == 1 else
                    "Look for a way to avoid the repeated work, then check it against the first example by hand.")
    attempt.hints_used = number
    await _set_live(db, attempt, hints=[*data.get("hints", []), {"n": number, "text": text,
                                                                  "at_s": int(timing(attempt).elapsed_s)}])
    await touch(db, attempt)
    return text, True


async def add_think_aloud(db: AsyncSession, attempt: CodingAttempt, text: str) -> None:
    data = live(attempt)
    await _set_live(db, attempt, think_aloud=[*data.get("think_aloud", []),
                                              {"t": int(timing(attempt).elapsed_s), "text": text[:2000]}])
    await touch(db, attempt)


async def mark_check(db: AsyncSession, attempt: CodingAttempt, name: str) -> None:
    data = live(attempt)
    await _set_live(db, attempt, checks_sent=[*data.get("checks_sent", []), name])


async def mark_silence_prompt(db: AsyncSession, attempt: CodingAttempt) -> None:
    await _set_live(db, attempt, silence_prompted_at=utcnow().isoformat())


def silent(attempt: CodingAttempt, threshold_s: float) -> bool:
    last = aware(attempt.last_activity_at) or aware(attempt.started_at)
    prompted = live(attempt).get("silence_prompted_at")
    prompted_dt = datetime.fromisoformat(prompted) if prompted else None
    now = utcnow()
    return clive.silent_for(now.timestamp(), last.timestamp(), prompted_dt.timestamp() if prompted_dt else None,
                            threshold_s)


# ── finishing ───────────────────────────────────────────────────────────────
async def finish(db: AsyncSession, session: InterviewSession, attempt: CodingAttempt, reason: str,
                 code: str | None = None, language: str | None = None, with_review: bool = True) -> dict[str, Any] | None:
    """Submit whatever code there is (even unfinished or not compiling): run every test in the sandbox, write the review
    (approach, complexity, one thing to improve, at most one follow-up) and set the next stage. Only one caller wins
    (the timer and an "I'm done" click can arrive together); the other gets None."""
    claimed = await db.execute(update(CodingAttempt).where(CodingAttempt.id == attempt.id, CodingAttempt.status == "open")
                               .values(status="closing"))
    await db.commit()
    if claimed.rowcount == 0:
        return None
    await db.refresh(attempt)
    if code is not None:
        attempt.code = code[: sandbox.MAX_CODE_CHARS]
    if language in sandbox.LANGUAGES:
        attempt.language = language
    problem = problems.get_problem(attempt.problem_id)
    tests = problems.all_tests(problem)
    t = timing(attempt)
    result = await coding_runs.run_code(attempt.language, attempt.code or "", problem, tests)
    attempt.sandbox, attempt.run_status = result["sandbox"], result["status"]
    attempt.tests_passed, attempt.tests_total = result["passed"], result["total"]
    attempt.results = {"run": result, "cases": coding_runs.visible_cases(result, tests, len(problem["examples"])),
                       "message": result["message"]}
    attempt.ended_reason, attempt.submitted_at = reason, utcnow()
    attempt.elapsed_s = min(t.limit_s, int(t.elapsed_s))
    data = live(attempt)
    parsed: creview.Review | None = None
    review_pending = False
    if with_review:
        said = " ".join(x["text"] for x in data.get("think_aloud", []))
        try:
            # The candidate is waiting for the review: after REVIEW_WAIT_S the interviewer moves on and the background
            # job writes it for the report (a local model queued behind the scoring can take two minutes).
            parsed, res = await asyncio.wait_for(get_llm().chat_json(
                "judge", creview.review_messages(problem, attempt.language, attempt.code or "", result,
                                                used_s=attempt.elapsed_s, limit_s=t.limit_s,
                                                hints=attempt.hints_used or 0, said=said),
                creview.Review, max_tokens=800), REVIEW_WAIT_S)
            attempt.review_model = res.model
            if not parsed.usable:
                raise ValueError("the review was empty")
        except asyncio.TimeoutError:
            log.warning("coding review for %s took longer than %s s; it will be written in the background",
                        attempt.id, REVIEW_WAIT_S)
            review_pending = True
        except Exception as exc:   # the model failed: keep the test result, say the review is missing
            log.warning("coding review failed for %s: %s", attempt.id, exc)
    attempt.review = parsed.model_dump() if parsed else None
    attempt.scores = creview.score(result["passed"], result["total"], parsed, hints_used=attempt.hints_used or 0)
    attempt.review_prompt_version = creview.REVIEW_VERSION
    attempt.status = "reviewed" if parsed else ("review_failed" if with_review and not review_pending else "reviewing")
    follow = ""
    if parsed and parsed.follow_up:
        candidate = qgen.clean_question(parsed.follow_up)
        follow = candidate if qgen.check_question(candidate, []) is None else ""
    spoken = (clive.spoken_review(parsed.model_dump(), passed=result["passed"], total=result["total"],
                                  run_status=result["status"]) if parsed else
              (f"{result['passed']} of {result['total']} tests pass. " + (
                  "My written review will be in your report." if review_pending else
                  "I could not write a full review this time; you will find the test results in your report.")))
    await _set_live(db, attempt, followup_question=follow or None, spoken_review=spoken)
    session.coding_stage = "review" if follow else "done"
    await db.commit()
    return {"attempt_id": str(attempt.id), "review_pending": review_pending, "spoken": spoken, "followup": follow or None, "passed": result["passed"], "total": result["total"],
            "run_status": result["status"], "sandbox": result["sandbox"], "elapsed_s": attempt.elapsed_s,
            "cases": attempt.results["cases"], "scores": attempt.scores}


async def answer_followup(db: AsyncSession, session: InterviewSession, attempt: CodingAttempt, text: str) -> None:
    await _set_live(db, attempt, followup_answer=text[:3000])
    session.coding_stage = "done"
    await db.commit()


async def close_open(db: AsyncSession, session: InterviewSession) -> str | None:
    """The candidate left (ended the interview, closed the tab) while the problem was open or its follow-up pending:
    submit what is saved, without a spoken review; the review runs as a background job."""
    attempt = await current(db, session)
    if attempt is None:
        return None
    if attempt.status == "open":
        await finish(db, session, attempt, "left", with_review=False)
    if session.coding_stage in ("active", "review"):
        session.coding_stage = "done"
        await db.commit()
    return str(attempt.id) if attempt.status == "reviewing" else None   # the caller enqueues review_coding_attempt


def report_section(attempt: CodingAttempt | None) -> dict[str, Any] | None:
    """The 'Coding question' part of the report (also the PDF)."""
    if attempt is None or attempt.status == "open":
        return None
    problem = problems.get_problem(attempt.problem_id) or {}
    data = live(attempt)
    review = attempt.review or {}
    return {
        "problem": {"id": attempt.problem_id, "title": problem.get("title"), "difficulty": problem.get("difficulty"),
                    "statement": problem.get("statement"), "topic": problem.get("topic")},
        "language": attempt.language, "code": attempt.code, "status": attempt.status,
        "time_used_s": attempt.elapsed_s, "time_limit_s": attempt.time_limit_s, "ended_reason": attempt.ended_reason,
        "tests_passed": attempt.tests_passed, "tests_total": attempt.tests_total, "run_status": attempt.run_status,
        "sandbox": attempt.sandbox, "hints_used": attempt.hints_used or 0, "hints": data.get("hints", []),
        "clarifications": data.get("clarifications", []), "scores": attempt.scores,
        "review": {k: review.get(k) for k in ("works", "approach", "time_complexity", "space_complexity", "improve",
                                              "edge_cases", "stronger_approach")} if review else None,
        "spoken_review": data.get("spoken_review"), "follow_up": data.get("followup_question"),
        "follow_up_answer": data.get("followup_answer"),
    }
