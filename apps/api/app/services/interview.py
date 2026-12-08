"""Interview orchestration: the fast path (answer -> next question) and the
background jobs (score a turn, build the report). See the AI pipeline diagram
in the project spec: the fast path never waits for the judge model."""
from __future__ import annotations

import asyncio
import logging
import statistics
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, AsyncIterator

from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.interviewer import (
    AdaptivePolicy, FixedPolicy, InterviewState, NextQuestion, QuestionBank, SkillModel, should_follow_up,
)
from core.interviewer import qgen
from core.interviewer.personas import get_persona, persona_for
from core.llm import LLMError
from core.llm.prompts import (
    ACK_SYSTEM, ACK_USER, PHRASE_SYSTEM, PHRASE_USER, QUICK_CHECK_SYSTEM, QUICK_CHECK_USER, REPORT_SYSTEM, REPORT_USER, REPORT_VERSION,
)
from core.rag import load_skills, skill_gap
from core.scoring import rubric_for, score_answer, score_answer_plain
from core.scoring.judge import JUDGE_VERSION
from core.speech import analyse_timing, detect_fillers

from ..models import Document, InterviewSession, SkillSnapshot, Turn, TurnScore, TurnSignals, User
from ..settings import get_settings
from . import practice
from .llm import get_llm
from .tracing import attributed
from .retrieval import as_context, retrieve

log = logging.getLogger(__name__)

BEHAVIOURAL_EXTRA = ("communication", "teamwork", "problem_solving", "ownership")
STYLES = {
    "mixed": "friendly but professional",
    "technical": "focused technical",
    "hr": "warm HR",
    "stress": "tough, sceptical senior",
    "panel": "friendly but professional panel",
}


def style_for(round_type: str, persona_id: str | None = None) -> str:
    """The interviewer's style: the panel persona's, else the round's."""
    persona = get_persona(persona_id)
    return persona.style if persona else STYLES.get(round_type, STYLES["mixed"])


@lru_cache
def bank() -> QuestionBank:
    return QuestionBank.load()


@lru_cache
def categories() -> dict[str, str]:
    return {s.id: s.category for s in load_skills()}


@lru_cache
def skill_names() -> dict[str, str]:
    return {s.id: s.name for s in load_skills()}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── small model calls on the fast path ──────────────────────────────────────
class _Say(BaseModel):
    say: str


class _QuickCheck(BaseModel):
    needs_followup: bool = False
    reason: str = ""
    followup_question: str = ""


class _Generated(BaseModel):
    question: str


async def phrase(round_type: str, previous_answer: str, question: str, resume_context: str,
                 persona_id: str | None = None) -> str:
    messages = [
        {"role": "system", "content": PHRASE_SYSTEM.format(style=style_for(round_type, persona_id))},
        {"role": "user", "content": PHRASE_USER.format(
            previous_answer=previous_answer[:800] or "(this is the first question)",
            question=question, resume_context=resume_context)},
    ]
    try:
        out, _ = await get_llm().chat_json("chat", messages, _Say)
        said = out.say.strip()
        # Guard against the model dropping the actual question.
        return said if "?" in said and len(said) < 600 else f"{said} {question}".strip()
    except LLMError as exc:
        log.warning("phrasing failed, asking the bank question as written: %s", exc)
        return ("Thanks. " if previous_answer else "") + question


async def acknowledge(round_type: str, question: str, answer: str,
                      persona_id: str | None = None) -> AsyncIterator[str]:
    """Stream one short sentence acknowledging the answer (live mode). It is
    spoken while the next question is still being planned."""
    messages = [
        {"role": "system", "content": ACK_SYSTEM.format(style=style_for(round_type, persona_id))},
        {"role": "user", "content": ACK_USER.format(question=question, answer=answer[:1500])},
    ]
    async for piece in get_llm().chat_stream("chat", messages, max_tokens=80):
        yield piece


async def quick_check(round_type: str, question: str, answer: str) -> _QuickCheck:
    messages = [
        {"role": "system", "content": QUICK_CHECK_SYSTEM.format()},
        {"role": "user", "content": QUICK_CHECK_USER.format(
            style=STYLES.get(round_type, STYLES["mixed"]), question=question, answer=answer[:2000])},
    ]
    try:
        out, _ = await get_llm().chat_json("chat", messages, _QuickCheck)
        return out
    except LLMError:
        # Model unavailable: fall back to a length heuristic.
        short = len(answer.split()) < 25
        return _QuickCheck(needs_followup=short, reason="short answer",
                           followup_question="Could you give me a specific example and what you personally did?" if short else "")


async def generate_question(skill: str, difficulty: int, resume_context: str) -> str:
    level = {1: "basic", 2: "intermediate", 3: "advanced"}.get(difficulty, "intermediate")
    messages = [
        {"role": "system", "content": "Write one interview question. Reply with JSON only: {\"question\": \"...\"}"},
        {"role": "user", "content": f"Skill: {skill_names().get(skill, skill)}\nLevel: {level}\n"
                                    f"Candidate background: {resume_context}"},
    ]
    try:
        out, _ = await get_llm().chat_json("judge", messages, _Generated)
        return out.question.strip()
    except LLMError:
        return f"Tell me about a time you used {skill_names().get(skill, skill)} and what you learned."


# ── session lifecycle ───────────────────────────────────────────────────────
def _skill_model_for(resume_md: str, jd_md: str) -> tuple[SkillModel, dict[str, Any]]:
    gap = skill_gap(resume_md, jd_md)
    cats = categories()
    required = [(h.skill.id, h.weight) for h in gap.required if cats[h.skill.id] != "behavioural"]
    if not required:  # thin JD: interview on the technical skills the resume shows
        required = [(h.skill.id, 0.7) for h in gap.shown if cats[h.skill.id] != "behavioural"][:4]
    behavioural = list(BEHAVIOURAL_EXTRA) + [h.skill.id for h in gap.required if cats[h.skill.id] == "behavioural"]
    model = SkillModel.from_priors(required, shown_in_resume=[h.skill.id for h in gap.shown], extra=behavioural)
    summary = {
        "coverage": gap.coverage,
        "required": [{"id": h.skill.id, "name": h.skill.name, "weight": h.weight} for h in gap.required],
        "matched": [h.skill.id for h in gap.matched],
        "missing": [{"id": h.skill.id, "name": h.skill.name, "evidence": h.evidence[:1]} for h in gap.missing],
    }
    return model, summary


async def _next_seq(db: AsyncSession, session_id: uuid.UUID) -> int:
    current = await db.scalar(select(func.max(Turn.seq)).where(Turn.session_id == session_id))
    return (current or 0) + 1


async def _plan_next(db: AsyncSession, session: InterviewSession, model: SkillModel,
                     previous_answer: str, acknowledge: bool = True) -> Turn | None:
    """Pick and word the next main question. With acknowledge=False (live
    mode, where a streamed acknowledgement is spoken separately) the text is
    the bare question."""
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id).order_by(Turn.seq))).scalars().all()
    main = [t for t in turns if not t.is_followup]
    state = InterviewState(
        round_type=session.round_type,
        max_questions=session.max_questions,
        asked=[t.bank_question_id or f"generated-{t.seq}" for t in main],
        asked_skills=[t.skill for t in main],
    )
    if session.policy == "fixed":
        policy = FixedPolicy()
    elif session.policy == practice.FOCUSED:   # practice session: every question on its one skill
        policy = AdaptivePolicy(max_per_skill=session.max_questions)
    else:
        policy = AdaptivePolicy()
    nxt = policy.choose(model, bank(), state, categories())
    if nxt is None:
        return None

    skill_name = skill_names().get(nxt.skill, nxt.skill)
    default_type = nxt.question.type if nxt.question else \
        ("behavioural" if categories().get(nxt.skill) == "behavioural" else "technical")
    generated_mode = session.question_source == "generated"
    persona = persona_for(session.round_type, default_type)   # panel: who asks this type of question
    if session.retrieval_mode == "none":
        resume_ctx = jd_ctx = "none"   # experiment arm: same text as a retrieval that found nothing
    else:
        query = f"{skill_name} {nxt.question.text if nxt.question else ''}"
        resume_ctx = as_context(await retrieve(db, [session.resume_id], query, k=2), max_chars=600)
        jd_ctx = as_context(await retrieve(db, [session.jd_id], query, k=2), max_chars=600) if generated_mode else ""

    gen = None
    if generated_mode:
        gen = await _generated(db, session, nxt, skill_name, default_type, jd_ctx=jd_ctx, resume_ctx=resume_ctx,
                               asked=[t.question_text for t in turns], previous_answer=previous_answer,
                               style=persona.style if persona else None)
    if gen is not None:
        # One model call wrote both the acknowledgement and the question: no phrase() call needed.
        said = f"{gen.ack or 'Thanks.'} {gen.question}" if previous_answer and acknowledge else gen.question
        qtype, bank_id, source = gen.type, None, "generated"
    else:
        if nxt.question is not None:
            base_text, qtype, bank_id = nxt.question.text, nxt.question.type, nxt.question.id
            source = "fallback" if generated_mode else "bank"
        else:   # the bank has nothing left for this skill
            base_text = await generate_question(nxt.skill, nxt.difficulty, resume_ctx)
            qtype, bank_id, source = default_type, None, "fallback"
        said = await phrase(session.round_type, previous_answer, base_text, resume_ctx,
                            persona.id if persona else None) if acknowledge else base_text

    turn = Turn(
        session_id=session.id, seq=await _next_seq(db, session.id), skill=nxt.skill, question_type=qtype,
        difficulty=nxt.difficulty, bank_question_id=bank_id, is_followup=False, question_text=said,
        question_source=source, persona=persona.id if persona else None,
        grounding=(gen.grounding or None) if gen else None,
        grounding_source=gen.grounding_source if gen else None,
        qgen_prompt_version=gen.prompt_version if gen else None, policy_reason=nxt.reason,
    )
    db.add(turn)
    await db.flush()
    return turn


async def _generated(db: AsyncSession, session: InterviewSession, nxt: NextQuestion, skill_name: str,
                     question_type: str, *, jd_ctx: str, resume_ctx: str, asked: list[str],
                     previous_answer: str, style: str | None = None) -> qgen.GeneratedQuestion | None:
    """A question written for this role, JD and resume, or None to fall back to the bank."""
    user = await db.get(User, session.user_id)
    try:
        gen = await qgen.generate_question(
            get_llm(), role_title=session.role_title, level=user.level if user else "fresher",
            round_type=session.round_type, skill_name=skill_name, difficulty=nxt.difficulty,
            question_type=question_type, jd_context=jd_ctx, resume_context=resume_ctx, asked_questions=asked,
            examples=qgen.bank_examples(bank().questions, nxt.skill, nxt.difficulty), previous_answer=previous_answer,
            style=style,
        )
    except LLMError as exc:
        log.warning("question generation failed, using a bank question: %s", exc)
        return None
    if gen is None:
        log.info("generated question for %s failed validation twice, using a bank question", nxt.skill)
    return gen


async def start_session(db: AsyncSession, *, user_id: uuid.UUID, resume: Document, jd: Document,
                        round_type: str, max_questions: int, role_title: str, policy: str,
                        retrieval_mode: str = "hybrid", judge_mode: str = "rubric",
                        question_source: str = "generated",
                        study_condition: str | None = None, focus_skill: str | None = None,
                        focus_mastery: float | None = None) -> tuple[InterviewSession, Turn]:
    model, gap_summary = _skill_model_for(resume.markdown or "", jd.markdown or "")
    if focus_skill:   # practice session (policy "focused"): only this skill, from its last estimate
        model = SkillModel.from_priors([(focus_skill, 1.0)])
        if focus_mastery is not None:
            model.skills[focus_skill].mastery = round(float(focus_mastery), 4)
    session = InterviewSession(
        user_id=user_id, resume_id=resume.id, jd_id=jd.id, role_title=role_title, round_type=round_type,
        max_questions=max_questions, policy=policy, retrieval_mode=retrieval_mode, judge_mode=judge_mode,
        study_condition=study_condition,
        question_source=question_source,
        skill_gap=gap_summary, skill_state=model.snapshot(),
        models_used=get_llm().config.describe(),
    )
    db.add(session)
    await db.flush()
    with attributed(user_id=user_id, session_id=session.id):
        first = await _plan_next(db, session, model, previous_answer="")
    if first is None:
        raise ValueError("No questions available for this interview setup.")
    await db.commit()
    return session, first


async def _locked_session(db: AsyncSession, session_id: uuid.UUID) -> InterviewSession | None:
    # populate_existing: always re-read the row, never trust a stale copy in the identity map.
    stmt = select(InterviewSession).where(InterviewSession.id == session_id).execution_options(populate_existing=True)
    if get_settings().is_postgres:
        stmt = stmt.with_for_update()   # two quick submits cannot both advance the interview
    return (await db.execute(stmt)).scalar_one_or_none()


async def current_turn(db: AsyncSession, session_id: uuid.UUID) -> Turn | None:
    return (await db.execute(
        select(Turn).where(Turn.session_id == session_id, Turn.answered_at.is_(None)).order_by(Turn.seq.desc())
    )).scalars().first()


def build_signals(turn_id: int, answer: str, words: list[dict] | None, eye_contact_pct: float | None,
                  posture_score: float | None = None, fidget_index: float | None = None) -> TurnSignals:
    fillers = detect_fillers(answer)
    sig = TurnSignals(
        turn_id=turn_id, words=fillers.total_words, filler_count=fillers.total_fillers,
        filler_rate_pct=fillers.filler_rate_pct, fillers=fillers.found, hedges=fillers.hedges,
        eye_contact_pct=eye_contact_pct, posture_score=posture_score, fidget_index=fidget_index, spoken=bool(words),
    )
    if words:
        timing = analyse_timing(words)
        sig.wpm, sig.pause_count = timing.wpm, timing.pause_count
        sig.long_pause_count, sig.mean_pause_s = timing.long_pause_count, timing.mean_pause_s
    return sig


async def submit_answer(db: AsyncSession, session: InterviewSession, answer: str, *,
                        words: list[dict] | None = None, eye_contact_pct: float | None = None,
                        posture_score: float | None = None, fidget_index: float | None = None,
                        pitch_variation_st: float | None = None, audio_key: str | None = None,
                        acknowledge: bool = True) -> dict[str, Any]:
    turn = await current_turn(db, session.id)
    if turn is None:
        raise LookupError("There is no open question in this session.")
    with attributed(user_id=session.user_id, session_id=session.id, turn_id=turn.id):
        return await _record_answer_and_plan(
            db, session, turn, answer, words=words, eye_contact_pct=eye_contact_pct, posture_score=posture_score,
            fidget_index=fidget_index, pitch_variation_st=pitch_variation_st, audio_key=audio_key,
            acknowledge=acknowledge)


async def _record_answer_and_plan(db: AsyncSession, session: InterviewSession, turn: Turn, answer: str, *,
                                  words: list[dict] | None, eye_contact_pct: float | None,
                                  posture_score: float | None, fidget_index: float | None,
                                  pitch_variation_st: float | None, audio_key: str | None,
                                  acknowledge: bool) -> dict[str, Any]:

    turn.answer_text, turn.answered_at, turn.audio_key = answer.strip(), utcnow(), audio_key
    signals = build_signals(turn.id, answer, words, eye_contact_pct, posture_score, fidget_index)
    signals.pitch_variation_st = pitch_variation_st
    db.add(signals)

    # Follow-up or move on? Count follow-ups already asked on this main question.
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id).order_by(Turn.seq))).scalars().all()
    followups = 0
    for t in reversed(turns):
        if not t.is_followup:
            break
        followups += 1

    check, next_turn = await quick_check(session.round_type, turn.question_text, answer), None
    if should_follow_up(check.needs_followup, followups, session.round_type) and check.followup_question.strip():
        next_turn = Turn(
            session_id=session.id, seq=turn.seq + 1, skill=turn.skill, question_type=turn.question_type,
            difficulty=turn.difficulty, is_followup=True, question_text=check.followup_question.strip(),
            question_source=turn.question_source, persona=turn.persona,   # the same interviewer follows up
            policy_reason=f"follow-up: {check.reason}",
        )
        db.add(next_turn)
        await db.flush()
    else:
        model = SkillModel.from_snapshot(session.skill_state or {})
        next_turn = await _plan_next(db, session, model, previous_answer=answer, acknowledge=acknowledge)

    done = next_turn is None
    if done:
        session.status, session.ended_at = "scoring", utcnow()
    await db.commit()
    main_asked = sum(1 for t in turns if not t.is_followup) + (1 if next_turn is not None and not next_turn.is_followup else 0)
    return {"answered_turn_id": turn.id, "next_turn": next_turn, "done": done,
            "progress": {"asked": min(main_asked, session.max_questions), "total": session.max_questions}}


async def record_latency(db: AsyncSession, turn_id: int, **ms: int | None) -> None:
    """Store how long the reply to this turn's answer took (transcribe_ms,
    first_say_ms, turn_ms); used for the report's median / p95."""
    values = {k: v for k, v in ms.items() if v is not None}
    if values:
        await db.execute(update(Turn).where(Turn.id == turn_id).values(**values))
        await db.commit()


async def end_early(db: AsyncSession, session: InterviewSession) -> None:
    open_turn = await current_turn(db, session.id)
    if open_turn is not None:
        await db.delete(open_turn)
    session.status, session.ended_at = "scoring", utcnow()
    await db.commit()


# ── background jobs ─────────────────────────────────────────────────────────
async def score_turn(db: AsyncSession, turn_id: int) -> None:
    claimed = await db.execute(
        update(Turn).where(Turn.id == turn_id, Turn.score_status == "pending").values(score_status="scoring")
    )
    await db.commit()
    if claimed.rowcount == 0:
        return   # already scored or being scored by another worker

    turn = await db.get(Turn, turn_id)
    session = await db.get(InterviewSession, turn.session_id)
    rubric = rubric_for(turn.question_type)
    with attributed(user_id=session.user_id, session_id=session.id, turn_id=turn.id):
        jd_ctx = "" if session.retrieval_mode == "none" else \
            as_context(await retrieve(db, [session.jd_id], turn.question_text, k=2), max_chars=600)
        # Score against the question that was actually asked (follow-ups included).
        if session.judge_mode == "plain":
            result = await score_answer_plain(get_llm(), turn.question_text, turn.answer_text or "",
                                              role_title=session.role_title, jd_context=jd_ctx)
        else:
            result = await score_answer(get_llm(), rubric, turn.question_text, turn.answer_text or "",
                                        role_title=session.role_title, jd_context=jd_ctx)

    turn.score_status, turn.overall, turn.confidence = result.status, result.overall, result.confidence
    turn.feedback, turn.model_answer_hint = result.feedback or None, result.model_answer_hint or None
    for c in result.criteria.values():
        db.add(TurnScore(turn_id=turn.id, criterion=c.name, score=c.score, std=c.std, evidence=c.evidence,
                         evidence_verified=c.evidence_verified, reason=c.reason, samples=c.samples,
                         model=result.model, prompt_version=result.prompt_version or JUDGE_VERSION,
                         rubric_version=result.rubric_version or rubric.version,
                         judge_mode=session.judge_mode, retrieval_mode=session.retrieval_mode))

    if result.status in ("ok", "no_answer") and result.overall is not None:
        locked = await _locked_session(db, session.id)
        model = SkillModel.from_snapshot(locked.skill_state or {})
        est = model.update(turn.skill, result.overall / 100.0, result.confidence)
        locked.skill_state = model.snapshot()
        db.add(SkillSnapshot(user_id=locked.user_id, session_id=locked.id, skill=turn.skill,
                             mastery=est.mastery, variance=est.variance))
    await db.commit()


class _PracticeItem(BaseModel):
    skill: str
    why: str
    how: str


class _ReportOut(BaseModel):
    summary: str
    strengths: list[str] = []
    practice_next: list[_PracticeItem] = []


def _mean(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(statistics.fmean(vals), 1) if vals else None


async def build_report(db: AsyncSession, session_id: uuid.UUID) -> None:
    session = await db.get(InterviewSession, session_id)
    if session is None:
        return
    turn_ids = (await db.execute(select(Turn.id).where(Turn.session_id == session_id,
                                                       Turn.answered_at.is_not(None)))).scalars().all()
    for tid in turn_ids:
        await score_turn(db, tid)
    for _ in range(60):   # wait for turns another worker is still scoring
        busy = await db.scalar(select(func.count()).where(Turn.session_id == session_id, Turn.score_status == "scoring"))
        if not busy:
            break
        await asyncio.sleep(2)

    await db.refresh(session)
    turns = (await db.execute(select(Turn).where(Turn.session_id == session_id, Turn.answered_at.is_not(None))
                              .order_by(Turn.seq))).scalars().all()
    scores = (await db.execute(select(TurnScore).where(TurnScore.turn_id.in_([t.id for t in turns])))).scalars().all()
    signals = (await db.execute(select(TurnSignals).where(TurnSignals.turn_id.in_([t.id for t in turns])))).scalars().all()

    by_criterion: dict[str, list[float]] = {}
    for s in scores:
        by_criterion.setdefault(s.criterion, []).append(s.score)
    spoken = [s for s in signals if s.spoken]
    speech = {
        "avg_wpm": _mean([s.wpm for s in spoken]),
        "filler_rate_pct": _mean([s.filler_rate_pct for s in signals]),
        "long_pauses": sum(s.long_pause_count or 0 for s in spoken),
        "eye_contact_pct": _mean([s.eye_contact_pct for s in signals]),
        "posture_score": _mean([s.posture_score for s in signals]),
        "fidget_index": _mean([s.fidget_index for s in signals]),
        "pitch_variation_st": _mean([s.pitch_variation_st for s in spoken]),
    }
    skills = {k: round(v["mastery"], 2) for k, v in (session.skill_state or {}).items() if v.get("observations")}
    overall = _mean([t.overall for t in turns])

    lines = []
    for t in turns:
        scale = " (out of 10)" if session.judge_mode == "plain" else ""   # plain judge scores 1-10
        crit = ", ".join(f"{s.criterion} {s.score:g}{scale}" for s in scores if s.turn_id == t.id)
        lines.append(f"- Q: {t.question_text}\n  scores: {crit or t.score_status}\n  feedback: {t.feedback or ''}")
    narrative: dict[str, Any]
    try:
        with attributed(user_id=session.user_id, session_id=session.id):
            out, _ = await get_llm().chat_json("judge", [
                {"role": "system", "content": REPORT_SYSTEM.format()},
                {"role": "user", "content": REPORT_USER.format(role=session.role_title or "not specified",
                                                               turns="\n".join(lines)[:6000], speech=speech,
                                                               skills=skills)},
            ], _ReportOut)
        narrative = out.model_dump()
    except LLMError as exc:
        log.warning("report narrative failed: %s", exc)
        weakest = sorted(skills.items(), key=lambda kv: kv[1])[:3]
        narrative = {
            "summary": "Your detailed scores are below. The written summary could not be generated this time.",
            "strengths": [],
            "practice_next": [{"skill": skill_names().get(k, k), "why": "Lowest estimated level in this session.",
                               "how": "Practise two more questions on this skill."} for k, _ in weakest],
        }

    session.report = {
        "overall": overall,
        "criteria": {k: round(statistics.fmean(v), 2) for k, v in by_criterion.items()},
        "speech": speech,
        "skills": skills,
        "failed_turns": [t.id for t in turns if t.score_status == "failed"],
        "prompt_version": REPORT_VERSION,
        **narrative,
    }
    session.overall_score, session.status = overall, "completed"
    session.ended_at = session.ended_at or utcnow()
    try:
        async with db.begin_nested():   # a savepoint: a failure here rolls back only the plan
            await practice.after_session(db, session)
    except Exception:   # the plan must never cost the user their report
        log.exception("practice plan update failed for session %s", session.id)
    await db.commit()
