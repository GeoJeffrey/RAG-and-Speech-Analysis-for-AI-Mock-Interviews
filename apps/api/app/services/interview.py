"""Interview orchestration: the fast path (answer -> next question) and the
background jobs (score a turn, build the report). See the AI pipeline diagram
in the project spec: the fast path never waits for the judge model."""
from __future__ import annotations

import asyncio
import logging
import re
import statistics
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, AsyncIterator, Sequence

from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import OperationalError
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
from core.rag.skills import find_skills
from core.scoring import rubric_for, score_answer, score_answer_plain
from core.scoring.judge import JUDGE_VERSION
from core.speech import analyse_timing, detect_fillers

from ..models import Document, InterviewSession, SkillSnapshot, Turn, TurnScore, TurnSignals, User
from ..settings import get_settings
from . import coding_live, practice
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


def _ack_sentence(said: str, question: str) -> str:
    sentences = qgen.split_sentences(said or "")
    ack = sentences[0].strip() if sentences else ""
    if (not ack or "?" in ack or len(ack.split()) > 25 or qgen._PREAMBLE.match(ack) or qgen._OPINION.search(ack)
            or qgen.jaccard(ack, question) >= 0.5):
        return "Thanks."
    return ack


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
        # Only the model's first sentence is used, and only as an acknowledgement. The question itself is always
        # the bank text as written: a small model once answered the question inside "say" and put its own
        # answer in front of it, and that was spoken as the first question.
        return f"{_ack_sentence(out.say, question)} {question}"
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


SUBSTANTIVE_WORDS = 60   # an answer this long is never "vague": no follow-up
GENERIC_FOLLOWUP = re.compile(r"^(can|could|would) you (please )?(provide|give) (me )?(a|an|more)\b", re.I)
FALLBACK_FOLLOWUPS = (
    "What was your own part in that, specifically?",
    "What was the result, and how did you know it worked?",
    "Which step was hardest, and how did you handle it?",
    "What would you do differently if you did it again?",
)


def _opening(question: str) -> str:
    """The first three words, lower-cased: follow-ups that start alike sound like a script."""
    return " ".join(re.findall(r"[a-z']+", question.lower())[:3])


def _fallback_followup(answer: str, used: Sequence[str]) -> str:
    start = sum(ord(ch) for ch in answer) % len(FALLBACK_FOLLOWUPS)
    order = FALLBACK_FOLLOWUPS[start:] + FALLBACK_FOLLOWUPS[:start]
    return next((q for q in order if q not in used), order[0])


async def quick_check(round_type: str, question: str, answer: str, asked: Sequence[str] = (),
                      used: Sequence[str] = ()) -> _QuickCheck:
    """Does this answer need a follow-up, and which one? Follow-ups are for vague or incomplete answers
    only. The follow-up text goes through the same validator as any question: it is cleaned, checked,
    retried once with the reason, and dropped (no follow-up) if it still fails."""
    if len(answer.split()) >= SUBSTANTIVE_WORDS:
        return _QuickCheck(needs_followup=False, reason="detailed answer")
    messages = [
        {"role": "system", "content": QUICK_CHECK_SYSTEM.format()},
        {"role": "user", "content": QUICK_CHECK_USER.format(
            style=STYLES.get(round_type, STYLES["mixed"]), question=question, answer=answer[:2000],
            used="; ".join(used) or "none")},
    ]
    for attempt in (1, 2):
        try:
            out, call = await get_llm().chat_json("chat", messages, _QuickCheck)
        except LLMError:
            # Model unavailable: fall back to a length heuristic.
            short = len(answer.split()) < 25
            return _QuickCheck(needs_followup=short, reason="short answer",
                               followup_question=_fallback_followup(answer, used) if short else "")
        if not out.needs_followup:
            return out
        followup = qgen.clean_question(out.followup_question)
        problem = qgen.check_question(followup, asked)
        if problem is None and GENERIC_FOLLOWUP.match(followup):
            problem = 'it opens with "Can you provide ..."; word it differently'
        if problem is None and _opening(followup) in {_opening(u) for u in used}:
            problem = "it starts the same way as an earlier follow-up; word it differently"
        if problem is None:
            out.followup_question = followup
            return out
        log.info("follow-up rejected (%s): %r", problem, followup)
        messages = messages + [
            {"role": "assistant", "content": call.text},
            {"role": "user", "content": f"That follow-up was rejected because {problem}. Reply with JSON only."},
        ]
    return _QuickCheck(needs_followup=False, reason="no valid follow-up wording")


def transition_for(next_turn: Turn | None) -> str:
    """The sentence that links the acknowledgement to the next question (spoken and captioned)."""
    if next_turn is None:
        return "That was the last question. Thank you, I'll put your feedback together now."
    if next_turn.is_followup:
        return "I'd like to ask a little more about that."
    name = skill_names().get(next_turn.skill, next_turn.skill)
    if categories().get(next_turn.skill) == "behavioural":
        return f"Let's talk about {name.lower()} next."
    return f"Let's move on to {name}."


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
    past = await recent_questions(db, session)
    state = InterviewState(
        round_type=session.round_type,
        max_questions=session.max_questions,
        asked=[t.bank_question_id or f"generated-{t.seq}" for t in main],
        asked_skills=[t.skill for t in main],
    )
    state.excluded = await excluded_bank_ids(db, session, [t.question_text for t in turns], past)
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
        evidence = None
    else:
        query = f"{skill_name} {nxt.question.text if nxt.question else ''}"
        resume_chunks = await retrieve(db, [session.resume_id], query, k=2)
        jd_chunks = await retrieve(db, [session.jd_id], query, k=2) if generated_mode else []
        resume_ctx = as_context(resume_chunks, max_chars=600)
        jd_ctx = as_context(jd_chunks, max_chars=600) if generated_mode else ""
        evidence = [{"doc": kind, "section": getattr(c, "section", ""), "text": (c.text or "")[:300]}
                    for kind, chunks in (("resume", resume_chunks), ("jd", jd_chunks)) for c in chunks]
        log.info("evidence for %s question %d (%s): %s", session.id, len(main) + 1, skill_name,
                 [f"{e['doc']}:{e['text'][:60]!r}" for e in evidence] or "none retrieved")

    gen = None
    if generated_mode:
        gen = await _generated(db, session, nxt, skill_name, default_type, jd_ctx=jd_ctx, resume_ctx=resume_ctx,
                               asked=[t.question_text for t in turns] + past, previous_answer=previous_answer,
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
        # The first question has nothing to acknowledge: it is asked as written, with no model rewrite.
        said = await phrase(session.round_type, previous_answer, base_text, resume_ctx,
                            persona.id if persona else None) if (acknowledge and previous_answer) else base_text

    turn = Turn(
        session_id=session.id, seq=await _next_seq(db, session.id), skill=nxt.skill, question_type=qtype,
        difficulty=nxt.difficulty, bank_question_id=bank_id, is_followup=False, question_text=said,
        question_source=source, persona=persona.id if persona else None,
        grounding=(gen.grounding or None) if gen else None,
        grounding_source=gen.grounding_source if gen else None, evidence=evidence,
        qgen_prompt_version=gen.prompt_version if gen else None, policy_reason=nxt.reason,
    )
    db.add(turn)
    await db.flush()
    return turn


RECENT_SESSIONS = 3


async def recent_questions(db: AsyncSession, session: InterviewSession) -> list[str]:
    """The questions this user was asked in their last three other sessions (practice sessions included)."""
    last = (select(InterviewSession.id).where(InterviewSession.user_id == session.user_id,
                                              InterviewSession.id != session.id)
            .order_by(InterviewSession.started_at.desc()).limit(RECENT_SESSIONS))
    rows = await db.execute(select(Turn.question_text, Turn.bank_question_id)
                            .where(Turn.session_id.in_(last), Turn.is_followup.is_(False)))
    return [r[0] for r in rows.all() if r[0]]


def _skill_terms(text: str) -> set[str]:
    """Skill ids whose name or alias appears in the text."""
    return {h.skill.id for h in find_skills(text)}


async def excluded_bank_ids(db: AsyncSession, session: InterviewSession, asked: Sequence[str],
                            past: Sequence[str]) -> set[str]:
    """Bank questions that must not be used in this session: one asked in this session or in the user's last
    three sessions (or near-identical to one), and one about a tool that appears in neither the job
    description nor the resume (a pandas question for a site-reliability job)."""
    jd = await db.get(Document, session.jd_id)
    resume = await db.get(Document, session.resume_id)
    return exclude_bank_ids(bank().questions, [*asked, *past],
                            (jd.markdown if jd else "") + chr(10) + (resume.markdown if resume else ""))


def exclude_bank_ids(questions: Sequence[Any], seen: Sequence[str], context_text: str) -> set[str]:
    context_skills = _skill_terms(context_text)
    out: set[str] = set()
    for q in questions:
        if qgen.near_duplicate(q.text, seen) is not None:
            out.add(q.id)
            continue
        mentioned = _skill_terms(q.text) - {q.skill}
        if mentioned and not mentioned & context_skills:
            out.add(q.id)   # names a technology the candidate and the job never mention
    return out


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
                        focus_mastery: float | None = None, include_coding: bool = False,
                        coding_language: str = "python") -> tuple[InterviewSession, Turn]:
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
        include_coding=include_coding, coding_language=coding_language if coding_language in ("python", "javascript") else "python",
        coding_stage="pending" if include_coding else "none",
        coding_after=coding_live.when(round_type, max_questions) if include_coding else None,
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
                        acknowledge: bool = True, allow_coding: bool = False) -> dict[str, Any]:
    turn = await current_turn(db, session.id)
    if turn is None:
        raise LookupError("There is no open question in this session.")
    with attributed(user_id=session.user_id, session_id=session.id, turn_id=turn.id):
        return await _record_answer_and_plan(
            db, session, turn, answer, words=words, eye_contact_pct=eye_contact_pct, posture_score=posture_score,
            fidget_index=fidget_index, pitch_variation_st=pitch_variation_st, audio_key=audio_key,
            acknowledge=acknowledge, allow_coding=allow_coding)


async def _record_answer_and_plan(db: AsyncSession, session: InterviewSession, turn: Turn, answer: str, *,
                                  words: list[dict] | None, eye_contact_pct: float | None,
                                  posture_score: float | None, fidget_index: float | None,
                                  pitch_variation_st: float | None, audio_key: str | None,
                                  acknowledge: bool, allow_coding: bool = False) -> dict[str, Any]:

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

    check, next_turn = await quick_check(
        session.round_type, turn.question_text, answer, asked=[t.question_text for t in turns],
        used=[t.question_text for t in turns if t.is_followup]), None
    if should_follow_up(check.needs_followup, followups, session.round_type) and check.followup_question.strip():
        next_turn = Turn(
            session_id=session.id, seq=turn.seq + 1, skill=turn.skill, question_type=turn.question_type,
            difficulty=turn.difficulty, is_followup=True, question_text=check.followup_question.strip(),
            question_source=turn.question_source, persona=turn.persona,   # the same interviewer follows up
            policy_reason=f"follow-up: {check.reason}",
        )
        db.add(next_turn)
        await db.flush()
    elif allow_coding and coding_live.due(session, sum(1 for t in turns if not t.is_followup)):
        # The coding question comes in here: the live handler starts it, then plan_after_coding() resumes.
        await db.commit()
        return {"answered_turn_id": turn.id, "next_turn": None, "done": False, "coding_due": True,
                "progress": {"asked": min(sum(1 for t in turns if not t.is_followup), session.max_questions),
                             "total": session.max_questions}}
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


async def plan_after_coding(db: AsyncSession, session: InterviewSession) -> dict[str, Any]:
    """The coding question is over: ask the next spoken question, or finish the interview."""
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id).order_by(Turn.seq))).scalars().all()
    model = SkillModel.from_snapshot(session.skill_state or {})
    with attributed(user_id=session.user_id, session_id=session.id):
        next_turn = await _plan_next(db, session, model, previous_answer="", acknowledge=False)
    done = next_turn is None
    if done:
        session.status, session.ended_at = "scoring", utcnow()
    await db.commit()
    asked = sum(1 for t in turns if not t.is_followup) + (0 if done else 1)
    return {"next_turn": next_turn, "done": done,
            "progress": {"asked": min(asked, session.max_questions), "total": session.max_questions}}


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
_slots: dict[int, asyncio.Semaphore] = {}


def _judge_slot() -> asyncio.Semaphore:
    """One semaphore per event loop (a semaphore belongs to the loop that made it)."""
    loop = id(asyncio.get_running_loop())
    if loop not in _slots:
        _slots[loop] = asyncio.Semaphore(max(1, get_settings().judge_concurrency))
    return _slots[loop]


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
        await db.commit()   # end the read transaction: the model call below takes seconds, and SQLite must not be held
        async with _judge_slot():
            if session.judge_mode == "plain":
                result = await score_answer_plain(get_llm(), turn.question_text, turn.answer_text or "",
                                                  role_title=session.role_title, jd_context=jd_ctx)
            else:
                result = await score_answer(get_llm(), rubric, turn.question_text, turn.answer_text or "",
                                            role_title=session.role_title, jd_context=jd_ctx)

    if result.status == "failed":
        log.warning("scoring turn %s failed: %s", turn_id, result.error)
    sid, uid, jmode, rmode, skill = session.id, session.user_id, session.judge_mode, session.retrieval_mode, turn.skill
    for attempt in range(8):   # a concurrent writer can make SQLite refuse at once; redo the short write from scratch
        try:
            await _save_score(db, turn_id, sid, uid, jmode, rmode, skill, rubric.version, result)
            return
        except OperationalError as exc:
            await db.rollback()
            if "locked" not in str(exc).lower() or attempt == 7:
                raise
            await asyncio.sleep(1.5)


async def _save_score(db, turn_id, sid, uid, jmode, rmode, skill, rubric_version, result) -> None:
    turn = await db.get(Turn, turn_id, populate_existing=True)
    turn.score_status, turn.overall, turn.confidence = result.status, result.overall, result.confidence
    turn.feedback, turn.model_answer_hint = result.feedback or None, result.model_answer_hint or None
    await db.execute(delete(TurnScore).where(TurnScore.turn_id == turn_id))
    for c in result.criteria.values():
        db.add(TurnScore(turn_id=turn_id, criterion=c.name, score=c.score, std=c.std, evidence=c.evidence,
                         evidence_verified=c.evidence_verified, reason=c.reason, samples=c.samples,
                         model=result.model, prompt_version=result.prompt_version or JUDGE_VERSION,
                         rubric_version=result.rubric_version or rubric_version,
                         judge_mode=jmode, retrieval_mode=rmode))
    if result.status in ("ok", "no_answer") and result.overall is not None:
        locked = await _locked_session(db, sid)
        model = SkillModel.from_snapshot(locked.skill_state or {})
        est = model.update(skill, result.overall / 100.0, result.confidence)
        locked.skill_state = model.snapshot()
        db.add(SkillSnapshot(user_id=locked.user_id, session_id=locked.id, skill=skill,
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


NO_ANSWERS_TEXT = ("You did not answer any questions in this interview, so there is no score, summary "
                   "or practice plan. Start another interview and answer at least one question to get feedback.")
NO_SCORES_TEXT = ("Your answers were saved, but none of them could be scored this time, so there is no score "
                  "or practice plan yet. Try finishing a new interview, or check that the scoring model is running.")
HOW_TO = {   # one thing the user can do alone, per rubric criterion (used when the model's text is unusable)
    "relevance": "Before you answer, say the question back in one sentence, then answer exactly that.",
    "correctness": "Write down the three facts you are least sure of and check each one in the official docs.",
    "depth": "Take one answer and add the why: for each claim, say what would go wrong without it.",
    "application": "Prepare one real example from your own work and tell it in four sentences: situation, task, action, result.",
    "clarity": "Answer out loud in 90 seconds, record it, and cut every sentence that does not move the answer forward.",
    "structure": "Practise the shape situation, action, result: one sentence each, in that order.",
    "specificity": "Add one number or one named tool to every claim in your answer.",
    "ownership": "Replace \"we\" with \"I\" where it is true, and say what you personally decided and did.",
    "reflection": "End each story with what you would change if you did it again.",
}
_THIRD_PERSON = re.compile(r"\b(the candidate|candidate's|candidates|the interviewee|they|their|them|he|she)\b", re.I)
_ASSESSOR = re.compile(r"^\s*(provide|assign|ask|give (the )?feedback|have the|encourage|review the|offer|conduct|"
                       r"assess|evaluate|recommend that)\b", re.I)


def _skill_blocks(turns: list[Turn], scores: list[TurnScore]) -> dict[str, dict[str, Any]]:
    """Per skill: only that skill's own answers, scores and feedback."""
    blocks: dict[str, dict[str, Any]] = {}
    for t in turns:
        b = blocks.setdefault(t.skill, {"name": skill_names().get(t.skill, t.skill), "lines": [], "criteria": {}})
        crit = {s.criterion: s.score for s in scores if s.turn_id == t.id}
        for k, v in crit.items():
            b["criteria"].setdefault(k, []).append(v)
        b["lines"].append(f"  Question: {t.question_text}\n  Answer: {(t.answer_text or '')[:350]}\n"
                          f"  Scores (1-5): {', '.join(f'{k} {v:g}' for k, v in crit.items()) or 'not scored'}\n"
                          f"  Feedback: {t.feedback or ''}")
    return blocks


def _narrative_problem(out: "_ReportOut", skill_names_used: set[str]) -> str | None:
    """Why the model's report text is unusable, or None."""
    texts = [out.summary, *out.strengths] + [f"{i.why} {i.how}" for i in out.practice_next]
    if not out.summary.strip():
        return "the summary is empty"
    if any(_THIRD_PERSON.search(x) for x in texts):
        return 'it talks about "the candidate"/"they"; speak to the reader as "you"'
    if any(_ASSESSOR.match(i.how) for i in out.practice_next):
        return "a practice item is an instruction for an assessor; write something the reader can do alone"
    if any(i.skill.strip().lower() not in skill_names_used for i in out.practice_next):
        return "a practice item names a skill that was not in the results; use only the listed skills"
    if len({i.skill.strip().lower() for i in out.practice_next}) < len(out.practice_next):
        return "two practice items are about the same skill; use one item per skill"
    return None


def fallback_narrative(overall: float | None, blocks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Plain, truthful text built only from the scores, used when the model's text fails twice."""
    rows = []
    for b in blocks.values():
        means = {k: statistics.fmean(v) for k, v in b["criteria"].items() if v}
        if means:
            rows.append((b["name"], statistics.fmean(means.values()), means))
    rows.sort(key=lambda r: r[1])
    n = sum(len(b["lines"]) for b in blocks.values())
    summary = f"You answered {n} question{'s' if n != 1 else ''}" + (f" and scored {overall:.0f} out of 100." if overall is not None else ".")
    if len(rows) > 1:
        summary += f" Your strongest skill was {rows[-1][0]} and the one to work on most is {rows[0][0]}."
    strengths = [f"In {name} you scored {mean:.1f} out of 5 on average." for name, mean, _ in reversed(rows) if mean >= 3.5][:3]
    practice = []
    for name, mean, means in rows[:3]:
        if mean >= 4.5:
            continue
        weakest = min(means, key=means.get)
        practice.append({"skill": name, "why": f"Your lowest mark in {name} was {weakest} ({means[weakest]:.1f} out of 5).",
                         "how": HOW_TO.get(weakest, "Pick one of your answers and rewrite it with one concrete detail.")})
    return {"summary": summary, "strengths": strengths, "practice_next": practice}


async def _narrative(session: InterviewSession, scored: list[Turn], scores: list[TurnScore],
                     speech: dict[str, Any], skills: dict[str, float], overall: float | None) -> dict[str, Any]:
    blocks = _skill_blocks(scored, scores)
    text = "\n".join(f"Skill: {b['name']}\n" + "\n".join(b["lines"]) for b in blocks.values())[:6000]
    allowed = {b["name"].lower() for b in blocks.values()}
    messages = [
        {"role": "system", "content": REPORT_SYSTEM.format()},
        {"role": "user", "content": REPORT_USER.format(role=session.role_title or "not specified", turns=text,
                                                       speech=speech, skills=skills)},
    ]
    last_error = "no reply"
    for attempt in (1, 2):
        try:
            with attributed(user_id=session.user_id, session_id=session.id):
                out, call = await get_llm().chat_json("judge", messages, _ReportOut)
        except LLMError as exc:
            last_error = str(exc)
            log.warning("report narrative failed (attempt %s): %s", attempt, exc)
            continue
        problem = _narrative_problem(out, allowed)
        if problem is None:
            return out.model_dump()
        log.info("report text rejected (%s)", problem)
        last_error = problem
        messages = messages + [{"role": "assistant", "content": call.text},
                               {"role": "user", "content": f"That report was rejected because {problem}. Reply with JSON only."}]
    log.warning("report text from the model was unusable (%s); using the plain version", last_error)
    return fallback_narrative(overall, blocks)


async def build_report(db: AsyncSession, session_id: uuid.UUID) -> None:
    session = await db.get(InterviewSession, session_id)
    if session is None:
        return
    turn_ids = (await db.execute(select(Turn.id).where(Turn.session_id == session_id,
                                                       Turn.answered_at.is_not(None)))).scalars().all()
    for tid in turn_ids:
        await score_turn(db, tid)
    # A turn the judge failed on has no score yet. Give it one more try before the report is written;
    # whatever still fails stays "not scored" (listed in failed_turns, left out of every average).
    for round_no in range(3):   # a restarting local model server needs a few seconds
        retry = (await db.execute(select(Turn.id).where(Turn.session_id == session_id,
                                                        Turn.score_status == "failed"))).scalars().all()
        if not retry:
            break
        if round_no:
            await asyncio.sleep(5)
        for tid in retry:
            await db.execute(update(Turn).where(Turn.id == tid).values(score_status="pending"))
        await db.commit()
        for tid in retry:
            await score_turn(db, tid)
    for _ in range(300):   # wait for turns another worker is still scoring (a local judge takes ~15 s per answer)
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

    scored = [t for t in turns if t.score_status == "ok" and t.overall is not None]
    narrative: dict[str, Any]
    if not turns:   # nothing was answered: say so, and make nothing up
        narrative = {"summary": NO_ANSWERS_TEXT, "strengths": [], "practice_next": []}
    elif not scored:
        narrative = {"summary": NO_SCORES_TEXT, "strengths": [], "practice_next": []}
    else:
        narrative = await _narrative(session, scored, scores, speech, skills, overall)

    session.report = {
        "overall": overall,
        "criteria": {k: round(statistics.fmean(v), 2) for k, v in by_criterion.items()},
        "speech": speech,
        "skills": skills,
        "failed_turns": [t.id for t in turns if t.score_status in ("failed", "scoring", "pending")],   # still unscored: not scored, not 0
        "answered": len(turns),
        "scored": len(scored),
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
