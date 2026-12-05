from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..jobs import enqueue
from ..models import InterviewSession, Turn, TurnScore, TurnSignals, User
from ..schemas import AnswerIn, AnswerOut, SessionCreateIn, SessionStartOut, SessionSummary, TurnOut
from ..security import current_user, llm_rate_limit
from ..services import interview
from ..services.storage import storage
from .documents import owned_document

router = APIRouter(prefix="/sessions", tags=["sessions"])
AUDIO_TYPES = {".webm", ".wav", ".mp3", ".m4a", ".ogg"}


def _turn_out(t: Turn) -> TurnOut:
    return TurnOut(id=t.id, seq=t.seq, skill=t.skill, question_type=t.question_type,
                   is_followup=t.is_followup, question_text=t.question_text)


async def owned_session(db: AsyncSession, user: User, session_id: uuid.UUID, *, lock: bool = False) -> InterviewSession:
    session = await (interview._locked_session(db, session_id) if lock else db.get(InterviewSession, session_id))
    if session is None or session.user_id != user.id:
        raise HTTPException(404, "Interview not found.")
    return session


@router.post("", response_model=SessionStartOut, status_code=201)
async def create_session(body: SessionCreateIn, user: User = Depends(llm_rate_limit),
                         db: AsyncSession = Depends(get_db)) -> SessionStartOut:
    resume = await owned_document(db, user, body.resume_id)
    jd = await owned_document(db, user, body.jd_id)
    if resume.kind != "resume" or jd.kind != "jd":
        raise HTTPException(400, "Pick one resume and one job description.")
    if resume.status != "ready" or jd.status != "ready":
        raise HTTPException(409, "Documents are still being processed; try again in a few seconds.")
    session, first = await interview.start_session(
        db, user_id=user.id, resume=resume, jd=jd, round_type=body.round_type,
        max_questions=body.max_questions, role_title=body.role_title or user.target_role, policy=body.policy,
        retrieval_mode=body.retrieval_mode, judge_mode=body.judge_mode, question_source=body.question_source,
    )
    return SessionStartOut(session_id=session.id, skill_gap=session.skill_gap or {}, first_turn=_turn_out(first))


async def _after_answer(result: dict, session: InterviewSession, background: BackgroundTasks) -> AnswerOut:
    await enqueue("score_turn", result["answered_turn_id"], background=background)
    if result["done"]:
        await enqueue("build_report", session.id, background=background)
    nxt = result["next_turn"]
    return AnswerOut(done=result["done"], next_turn=_turn_out(nxt) if nxt else None, progress=result["progress"])


@router.post("/{session_id}/answer", response_model=AnswerOut)
async def answer_text(session_id: uuid.UUID, body: AnswerIn, background: BackgroundTasks,
                      user: User = Depends(llm_rate_limit), db: AsyncSession = Depends(get_db)) -> AnswerOut:
    session = await owned_session(db, user, session_id, lock=True)
    if session.status != "active":
        raise HTTPException(409, "This interview has ended.")
    try:
        result = await interview.submit_answer(db, session, body.text, words=body.words,
                                               eye_contact_pct=body.eye_contact_pct)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    return await _after_answer(result, session, background)


@router.post("/{session_id}/answer/audio", response_model=AnswerOut)
async def answer_audio(session_id: uuid.UUID, background: BackgroundTasks, audio: UploadFile = File(...),
                       eye_contact_pct: float | None = Form(default=None, ge=0, le=100),
                       user: User = Depends(llm_rate_limit), db: AsyncSession = Depends(get_db)) -> AnswerOut:
    """Spoken answer: transcribed locally with faster-whisper (word timestamps),
    then handled like a text answer plus pace, pause and pitch features."""
    session = await owned_session(db, user, session_id, lock=True)
    if session.status != "active":
        raise HTTPException(409, "This interview has ended.")
    suffix = Path(audio.filename or "answer.webm").suffix.lower() or ".webm"
    if suffix not in AUDIO_TYPES:
        raise HTTPException(400, "Unsupported audio format.")
    key = storage.save(await audio.read(), suffix, prefix=f"{user.id}/audio/{session.id}")
    path = str(storage.path(key))

    from core.speech.transcribe import pitch_track, transcribe   # heavy, optional dependencies
    from core.speech.prosody import pitch_variation_semitones

    transcript = await asyncio.to_thread(transcribe, path)
    try:
        pitch = pitch_variation_semitones(await asyncio.to_thread(pitch_track, path))
    except Exception:
        pitch = None   # librosa missing or audio too short: pitch is optional
    words = [{"word": w.word, "start": w.start, "end": w.end} for w in transcript.words]
    try:
        result = await interview.submit_answer(db, session, transcript.text, words=words,
                                               eye_contact_pct=eye_contact_pct, pitch_variation_st=pitch,
                                               audio_key=key)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    out = await _after_answer(result, session, background)
    out.transcript = transcript.text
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
        "turns": [{**_turn_out(t).model_dump(), "answer_text": t.answer_text} for t in turns],
        "open_turn": _turn_out(open_turn).model_dump() if open_turn else None,
    }


@router.get("/{session_id}/report")
async def get_report(session_id: uuid.UUID, user: User = Depends(current_user),
                     db: AsyncSession = Depends(get_db)) -> dict:
    session = await owned_session(db, user, session_id)
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id, Turn.answered_at.is_not(None))
                              .order_by(Turn.seq))).scalars().all()
    ids = [t.id for t in turns]
    scores = (await db.execute(select(TurnScore).where(TurnScore.turn_id.in_(ids)))).scalars().all() if ids else []
    signals = {s.turn_id: s for s in (await db.execute(select(TurnSignals).where(TurnSignals.turn_id.in_(ids)))).scalars()} if ids else {}
    return {
        "status": session.status,                      # "scoring" until the report job finishes
        "overall": session.overall_score,
        "report": session.report,
        "skill_gap": session.skill_gap,
        "models_used": session.models_used,
        "retrieval_mode": session.retrieval_mode,
        "judge_mode": session.judge_mode,
        "question_source": session.question_source,
        "turns": [
            {
                "seq": t.seq, "skill": t.skill, "question_type": t.question_type, "is_followup": t.is_followup,
                "question": t.question_text, "answer": t.answer_text, "score_status": t.score_status,
                "overall": t.overall, "confidence": t.confidence, "feedback": t.feedback,
                "model_answer_hint": t.model_answer_hint,
                "question_source": t.question_source,
                "grounding": t.grounding, "grounding_source": t.grounding_source,
                "criteria": [{"name": s.criterion, "score": s.score, "evidence": s.evidence, "reason": s.reason}
                             for s in scores if s.turn_id == t.id],
                "signals": None if t.id not in signals else {
                    "wpm": signals[t.id].wpm, "filler_rate_pct": signals[t.id].filler_rate_pct,
                    "fillers": signals[t.id].fillers, "hedges": signals[t.id].hedges,
                    "pause_count": signals[t.id].pause_count, "eye_contact_pct": signals[t.id].eye_contact_pct,
                },
            }
            for t in turns
        ],
    }
