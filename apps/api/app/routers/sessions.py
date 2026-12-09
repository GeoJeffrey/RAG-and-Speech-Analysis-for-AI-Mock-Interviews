from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.interviewer.personas import PANEL, get_persona, load_personas

from ..db import get_db
from ..jobs import enqueue
from ..models import InterviewSession, ModelCall, Turn, TurnScore, TurnSignals, User
from ..settings import get_settings
from ..schemas import AnswerIn, AnswerOut, SessionCreateIn, SessionStartOut, SessionSummary, TurnOut
from ..security import current_user, llm_rate_limit
from ..services import coding_live, emotion, interview, study
from ..services import tracing
from ..services.llm import get_llm
from ..services.report_pdf import build_report_pdf
from ..services.speech import DIDNT_CATCH, heard_nothing, session_hotwords, transcribe_answer
from ..services.storage import storage
from .documents import owned_document

router = APIRouter(prefix="/sessions", tags=["sessions"])
log = logging.getLogger(__name__)
AUDIO_TYPES = {".webm", ".wav", ".mp3", ".m4a", ".ogg"}


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _turn_out(t: Turn) -> TurnOut:
    persona = get_persona(t.persona)
    return TurnOut(id=t.id, seq=t.seq, skill=t.skill, question_type=t.question_type,
                   is_followup=t.is_followup, question_text=t.question_text,
                   persona=persona.public() if persona else None)


async def owned_session(db: AsyncSession, user: User, session_id: uuid.UUID, *, lock: bool = False) -> InterviewSession:
    session = await (interview._locked_session(db, session_id) if lock else db.get(InterviewSession, session_id))
    if session is None or session.user_id != user.id:
        raise HTTPException(404, "Interview not found.")
    return session


@router.post("", response_model=SessionStartOut, status_code=201)
async def create_session(body: SessionCreateIn, user: User = Depends(llm_rate_limit),
                         db: AsyncSession = Depends(get_db)) -> SessionStartOut:
    settings = get_settings()
    switches = {"policy": body.policy, "retrieval_mode": body.retrieval_mode, "judge_mode": body.judge_mode,
                "question_source": body.question_source}
    condition = None
    if settings.study_mode:
        if user.study_consent_version != settings.consent_version:
            raise HTTPException(403, "consent_required")
        # The participant's assigned condition decides the experiment switches, not the browser.
        condition = await study.assignment_for(db, user, study.parse_factors(settings.study_factors))
        switches.update(study.as_switches(condition))
    resume = await owned_document(db, user, body.resume_id)
    jd = await owned_document(db, user, body.jd_id)
    if resume.kind != "resume" or jd.kind != "jd":
        raise HTTPException(400, "Pick one resume and one job description.")
    if resume.status != "ready" or jd.status != "ready":
        raise HTTPException(409, "Documents are still being processed; try again in a few seconds.")
    session, first = await interview.start_session(
        db, user_id=user.id, resume=resume, jd=jd, round_type=body.round_type,
        max_questions=body.max_questions, role_title=body.role_title or user.target_role, **switches,
        study_condition=condition,
        include_coding=coding_live.enabled_for(body.round_type, body.include_coding),
        coding_language=body.coding_language,
    )
    return SessionStartOut(session_id=session.id, skill_gap=session.skill_gap or {}, first_turn=_turn_out(first))


async def _after_answer(result: dict, session: InterviewSession, background: BackgroundTasks) -> AnswerOut:
    await enqueue("score_turn", result["answered_turn_id"], background=background)
    await emotion.after_answer(result["answered_turn_id"], background)   # no-op unless VOICE_EMOTION=1
    if result["done"]:
        await enqueue("build_report", session.id, background=background)
    nxt = result["next_turn"]
    return AnswerOut(done=result["done"], next_turn=_turn_out(nxt) if nxt else None, progress=result["progress"])


@router.post("/{session_id}/answer", response_model=AnswerOut)
async def answer_text(session_id: uuid.UUID, body: AnswerIn, background: BackgroundTasks,
                      user: User = Depends(llm_rate_limit), db: AsyncSession = Depends(get_db)) -> AnswerOut:
    started = time.perf_counter()
    session = await owned_session(db, user, session_id, lock=True)
    if session.status != "active":
        raise HTTPException(409, "This interview has ended.")
    try:
        result = await interview.submit_answer(db, session, body.text, words=body.words,
                                               eye_contact_pct=body.eye_contact_pct,
                                               posture_score=body.posture_score, fidget_index=body.fidget_index)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    await interview.record_latency(db, result["answered_turn_id"], turn_ms=_ms_since(started))
    return await _after_answer(result, session, background)


@router.post("/{session_id}/answer/audio", response_model=AnswerOut)
async def answer_audio(session_id: uuid.UUID, background: BackgroundTasks, audio: UploadFile = File(...),
                       eye_contact_pct: float | None = Form(default=None, ge=0, le=100),
                       posture_score: float | None = Form(default=None, ge=0, le=100),
                       fidget_index: float | None = Form(default=None, ge=0, le=100),
                       user: User = Depends(llm_rate_limit), db: AsyncSession = Depends(get_db)) -> AnswerOut:
    """Spoken answer: transcribed locally with faster-whisper (word timestamps),
    then handled like a text answer plus pace, pause and pitch features."""
    session = await owned_session(db, user, session_id, lock=True)
    if session.status != "active":
        raise HTTPException(409, "This interview has ended.")
    suffix = Path(audio.filename or "answer.webm").suffix.lower() or ".webm"
    if suffix not in AUDIO_TYPES:
        raise HTTPException(400, "Unsupported audio format.")
    started = time.perf_counter()
    data = await audio.read()
    key = storage.save(data, suffix, prefix=f"{user.id}/audio/{session.id}")
    spoken = await transcribe_answer(str(storage.path(key)), hotwords=await session_hotwords(db, session))
    log.info("answer audio: %d bytes, %.1f s, peak %.4f, transcribed in %d ms, %d words",
             len(data), spoken.duration_s, spoken.peak, spoken.transcribe_ms, len(spoken.words))
    if heard_nothing(spoken):   # keep the question open rather than store an empty answer
        storage.delete(key)
        raise HTTPException(422, DIDNT_CATCH)
    try:
        result = await interview.submit_answer(db, session, spoken.text, words=spoken.words,
                                               eye_contact_pct=eye_contact_pct, posture_score=posture_score,
                                               fidget_index=fidget_index, pitch_variation_st=spoken.pitch_variation_st, audio_key=key)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    await interview.record_latency(db, result["answered_turn_id"], transcribe_ms=spoken.transcribe_ms,
                                   turn_ms=_ms_since(started))
    out = await _after_answer(result, session, background)
    out.transcript = spoken.text
    return out


@router.post("/{session_id}/end", status_code=202)
async def end_session(session_id: uuid.UUID, background: BackgroundTasks, user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    session = await owned_session(db, user, session_id, lock=True)
    if session.status == "active":
        await interview.end_early(db, session)
        await enqueue("build_report", session.id, background=background)
    return {"status": session.status}


@router.get("", response_model=list[SessionSummary])
async def list_sessions(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[SessionSummary]:
    rows = await db.execute(select(InterviewSession).where(InterviewSession.user_id == user.id)
                            .order_by(InterviewSession.started_at.desc()))
    return [SessionSummary(id=s.id, role_title=s.role_title, round_type=s.round_type, status=s.status,
                           overall_score=s.overall_score, started_at=s.started_at, ended_at=s.ended_at)
            for s in rows.scalars()]


@router.get("/{session_id}")
async def get_session(session_id: uuid.UUID, user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    """Session state, used to resume an interview after a page reload."""
    session = await owned_session(db, user, session_id)
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id).order_by(Turn.seq))).scalars().all()
    open_turn = next((t for t in reversed(turns) if t.answered_at is None), None)
    return {
        "id": str(session.id), "status": session.status, "round_type": session.round_type,
        "role_title": session.role_title, "max_questions": session.max_questions, "skill_gap": session.skill_gap,
        "retrieval_mode": session.retrieval_mode, "judge_mode": session.judge_mode,
        "question_source": session.question_source,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        # Who is on the call: both panel interviewers, or [] for a single interviewer.
        "interviewers": [p.public() for p in load_personas().values()] if session.round_type == PANEL else [],
        "turns": [{**_turn_out(t).model_dump(), "answer_text": t.answer_text} for t in turns],
        "open_turn": _turn_out(open_turn).model_dump() if open_turn else None,
        "coding": await _coding_state(db, session),
    }


async def _coding_state(db: AsyncSession, session: InterviewSession) -> dict | None:
    """The coding question in progress (problem, code, server-side clock), so a reload resumes it."""
    if session.coding_stage not in ("active", "review"):
        return {"stage": session.coding_stage, "include": session.include_coding}
    attempt = await coding_live.current(db, session)
    return coding_live.snapshot(attempt, session) if attempt else None


@router.get("/{session_id}/report")
async def get_report(session_id: uuid.UUID, user: User = Depends(current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    session = await owned_session(db, user, session_id)
    return await report_payload(db, session)


@router.get("/{session_id}/report.pdf")
async def get_report_pdf(session_id: uuid.UUID, user: User = Depends(current_user),
                         db: AsyncSession = Depends(get_db)) -> Response:
    """The same report as a PDF (same payload, same wording and charts as the web page)."""
    session = await owned_session(db, user, session_id)
    payload = await report_payload(db, session)
    if payload["status"] != "completed" or not payload["report"]:
        raise HTTPException(409, "The report is not ready yet.")
    content = build_report_pdf(payload, role=session.role_title,
                               started_at=session.started_at.isoformat() if session.started_at else None,
                               skill_names=interview.skill_names())
    day = session.started_at.strftime("%Y-%m-%d") if session.started_at else "session"
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="interview-report-{day}.pdf"'})


async def report_payload(db: AsyncSession, session: InterviewSession) -> dict:
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id, Turn.answered_at.is_not(None))
                              .order_by(Turn.seq))).scalars().all()
    ids = [t.id for t in turns]
    scores = (await db.execute(select(TurnScore).where(TurnScore.turn_id.in_(ids)))).scalars().all() if ids else []
    signals = {s.turn_id: s for s in (await db.execute(select(TurnSignals).where(TurnSignals.turn_id.in_(ids)))).scalars()} if ids else {}
    calls = (await db.execute(select(ModelCall).where(ModelCall.session_id == session.id))).scalars().all()
    return {
        "usage": tracing.usage_summary(list(calls), get_llm().config.usd_to_inr),
        "latency": tracing.latency_summary([t.turn_ms for t in turns], [t.first_say_ms for t in turns]),
        "status": session.status,                      # "scoring" until the report job finishes
        "overall": session.overall_score,
        "report": session.report,
        "skill_gap": session.skill_gap,
        "models_used": session.models_used,
        "retrieval_mode": session.retrieval_mode,
        "judge_mode": session.judge_mode,
        "question_source": session.question_source,
        "coding": coding_live.report_section(await coding_live.current(db, session)),
        "turns": [
            {
                "seq": t.seq, "skill": t.skill, "question_type": t.question_type, "is_followup": t.is_followup,
                "question": t.question_text, "answer": t.answer_text, "score_status": t.score_status,
                "overall": t.overall, "confidence": t.confidence, "feedback": t.feedback,
                "model_answer_hint": t.model_answer_hint,
                "question_source": t.question_source, "interrupted": t.interrupted,
                "persona": _turn_out(t).persona,
                "grounding": t.grounding, "grounding_source": t.grounding_source,
                "criteria": [{"name": s.criterion, "score": s.score, "evidence": s.evidence, "reason": s.reason}
                             for s in scores if s.turn_id == t.id],
                "signals": None if t.id not in signals else {
                    "wpm": signals[t.id].wpm, "filler_rate_pct": signals[t.id].filler_rate_pct,
                    "fillers": signals[t.id].fillers, "hedges": signals[t.id].hedges,
                    "pause_count": signals[t.id].pause_count, "eye_contact_pct": signals[t.id].eye_contact_pct,
                    "posture_score": signals[t.id].posture_score, "fidget_index": signals[t.id].fidget_index,
                },
            }
            for t in turns
        ],
    }
