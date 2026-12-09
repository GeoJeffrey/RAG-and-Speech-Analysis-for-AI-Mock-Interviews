"""Database tables.

The skill taxonomy, rubrics and question bank live in YAML under data/ (they
are versioned with the code); the database stores what users create.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql.expression import false as sa_false

from .db import Base
from .settings import get_settings

EMBED_DIM = 768  # must match config/models.yaml -> roles.embed.dimensions


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _embedding_type():
    """pgvector `vector(n)` on Postgres (enables cosine distance in SQL),
    a JSON list elsewhere (SQLite dev runs and tests)."""
    if get_settings().is_postgres:
        from pgvector.sqlalchemy import Vector

        return Vector(EMBED_DIM)
    return JSON()


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(200), default="")
    target_role: Mapped[str] = mapped_column(String(200), default="")
    level: Mapped[str] = mapped_column(String(50), default="fresher")
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Study consent (data/consent.md): which version was accepted, and when.
    study_consent_version: Mapped[str | None] = mapped_column(String(40))
    study_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))                      # resume | jd
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str | None] = mapped_column(String(255))       # None for pasted text
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | ready | failed
    error: Mapped[str | None] = mapped_column(Text)
    markdown: Mapped[str | None] = mapped_column(Text)
    skills: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)  # [{id, weight, evidence}]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(_embedding_type())
    document: Mapped[Document] = relationship(back_populates="chunks")


class InterviewSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    resume_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    jd_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    role_title: Mapped[str] = mapped_column(String(200), default="")
    round_type: Mapped[str] = mapped_column(String(20), default="mixed")
    policy: Mapped[str] = mapped_column(String(20), default="adaptive")   # adaptive | fixed (experiments)
    max_questions: Mapped[int] = mapped_column(Integer, default=8)
    # Experiment switches (thesis): "none" gives the interviewer and judge no retrieved context;
    # "plain" scores with one holistic 1-10 score instead of the rubric judge.
    retrieval_mode: Mapped[str] = mapped_column(String(20), default="hybrid", server_default="hybrid")  # hybrid | none
    judge_mode: Mapped[str] = mapped_column(String(20), default="rubric", server_default="rubric")      # rubric | plain
    # "generated": the model writes each question for this role/JD/resume; "bank": hand-written
    # questions only (RQ1 baseline). Sessions from before this switch were bank sessions (migration 0003).
    question_source: Mapped[str] = mapped_column(String(20), default="generated",
                                                 server_default="generated")                         # generated | bank
    # Study mode: the participant's assigned condition, e.g. "question_source=bank;retrieval_mode=hybrid".
    study_condition: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="active")   # active | scoring | completed
    # A coding question inside the interview (core/coding/live.py): none | pending | active | review | done.
    include_coding: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    coding_language: Mapped[str] = mapped_column(String(20), default="python", server_default="python")
    coding_stage: Mapped[str] = mapped_column(String(20), default="none", server_default="none")
    coding_after: Mapped[int | None] = mapped_column(Integer)   # spoken main questions answered before it comes in
    skill_gap: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    skill_state: Mapped[dict[str, Any] | None] = mapped_column(JSON)    # SkillModel snapshot
    overall_score: Mapped[float | None] = mapped_column(Float)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    models_used: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    turns: Mapped[list["Turn"]] = relationship(back_populates="session", order_by="Turn.seq",
                                                cascade="all, delete-orphan")


class Turn(Base):
    """One question asked (follow-ups included) and the candidate's answer."""

    __tablename__ = "turns"
    __table_args__ = (UniqueConstraint("session_id", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    skill: Mapped[str] = mapped_column(String(50))
    question_type: Mapped[str] = mapped_column(String(20))
    difficulty: Mapped[int] = mapped_column(Integer, default=2)
    bank_question_id: Mapped[str | None] = mapped_column(String(50))
    is_followup: Mapped[bool] = mapped_column(Boolean, default=False)
    question_text: Mapped[str] = mapped_column(Text)               # what was actually said
    # Where the question text came from: generated (qgen), bank, or fallback (generation failed,
    # or the bank had no question left). Follow-ups keep the source of the question they follow.
    question_source: Mapped[str] = mapped_column(String(20), default="bank", server_default="bank")
    grounding: Mapped[str | None] = mapped_column(Text)            # verified resume/JD quote the question is based on
    grounding_source: Mapped[str | None] = mapped_column(String(10))   # resume | jd
    # What retrieval returned for this question: [{"doc": "resume|jd", "section", "text"}] (study analysis, debugging).
    evidence: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    qgen_prompt_version: Mapped[str | None] = mapped_column(String(50))
    # Latency of the reply to this turn's answer (live and HTTP paths), for the report's
    # median / p95: speech-to-text, time to the first streamed word, and the whole turn.
    transcribe_ms: Mapped[int | None] = mapped_column(Integer)
    first_say_ms: Mapped[int | None] = mapped_column(Integer)
    turn_ms: Mapped[int | None] = mapped_column(Integer)
    # The candidate started talking while the interviewer was still asking this question (barge-in).
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    persona: Mapped[str | None] = mapped_column(String(30))    # panel round: who asked (data/personas.yaml)
    policy_reason: Mapped[str] = mapped_column(Text, default="")
    answer_text: Mapped[str | None] = mapped_column(Text)
    audio_key: Mapped[str | None] = mapped_column(String(255))
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    score_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | ok | failed | no_answer
    overall: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)
    feedback: Mapped[str | None] = mapped_column(Text)
    model_answer_hint: Mapped[str | None] = mapped_column(Text)
    session: Mapped[InterviewSession] = relationship(back_populates="turns")
    scores: Mapped[list["TurnScore"]] = relationship(cascade="all, delete-orphan")
    signals: Mapped["TurnSignals | None"] = relationship(cascade="all, delete-orphan", uselist=False)


class TurnScore(Base):
    """One rubric criterion for one turn. A failed scoring run writes no rows."""

    __tablename__ = "turn_scores"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), index=True)
    criterion: Mapped[str] = mapped_column(String(50))
    score: Mapped[float] = mapped_column(Float)
    std: Mapped[float] = mapped_column(Float, default=0.0)
    evidence: Mapped[str] = mapped_column(Text, default="")
    evidence_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    samples: Mapped[int] = mapped_column(Integer, default=1)
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str] = mapped_column(String(50))
    rubric_version: Mapped[str] = mapped_column(String(50))
    # Copied from the session when scored, so every score row says which experiment arm produced it.
    judge_mode: Mapped[str] = mapped_column(String(20), default="rubric", server_default="rubric")
    retrieval_mode: Mapped[str] = mapped_column(String(20), default="hybrid", server_default="hybrid")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TurnSignals(Base):
    __tablename__ = "turn_signals"
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True)
    words: Mapped[int] = mapped_column(Integer, default=0)
    wpm: Mapped[float | None] = mapped_column(Float)
    pause_count: Mapped[int | None] = mapped_column(Integer)
    long_pause_count: Mapped[int | None] = mapped_column(Integer)
    mean_pause_s: Mapped[float | None] = mapped_column(Float)
    pitch_variation_st: Mapped[float | None] = mapped_column(Float)
    filler_count: Mapped[int] = mapped_column(Integer, default=0)
    filler_rate_pct: Mapped[float] = mapped_column(Float, default=0.0)
    fillers: Mapped[dict[str, int] | None] = mapped_column(JSON)
    hedges: Mapped[dict[str, int] | None] = mapped_column(JSON)
    eye_contact_pct: Mapped[float | None] = mapped_column(Float)   # computed in the browser
    posture_score: Mapped[float | None] = mapped_column(Float)     # 0-100, browser (MediaPipe pose)
    fidget_index: Mapped[float | None] = mapped_column(Float)      # 0-100, browser (MediaPipe pose)
    spoken: Mapped[bool] = mapped_column(Boolean, default=False)


class SkillSnapshot(Base):
    """Skill estimates after each scored turn: the history behind progress charts."""

    __tablename__ = "skill_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str] = mapped_column(String(50), index=True)
    mastery: Mapped[float] = mapped_column(Float)
    variance: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelCall(Base):
    """One model attempt (failed ones included): tokens, latency and cost, attributed
    to the user / session / turn it was made for (services/tracing.py)."""

    __tablename__ = "model_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    turn_id: Mapped[int | None] = mapped_column(ForeignKey("turns.id", ondelete="SET NULL"))
    role: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(120))
    provider: Mapped[str] = mapped_column(String(30))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)          # None: API model without a price
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StudyAssignment(Base):
    """The experiment condition a study participant was assigned (once, at their first interview)."""
    __tablename__ = "study_assignments"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    condition: Mapped[str] = mapped_column(String(200), index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PracticeItem(Base):
    """A weak skill on the user's practice plan, reviewed with spaced repetition (services/practice.py).

    `stage` is the review that comes next: 0 = the 1-day review, then 3, 7 and 14 days.
    Passing the 14-day review completes the item; failing any review starts it again at 1 day."""
    __tablename__ = "practice_items"
    __table_args__ = (UniqueConstraint("user_id", "skill"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str] = mapped_column(String(50))
    stage: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    mastery: Mapped[float | None] = mapped_column(Float)              # latest estimate, 0-1
    reviews: Mapped[int] = mapped_column(Integer, default=0)          # practice sessions finished
    # Where the weakness was found (its resume and JD are reused for practice) and the latest practice session.
    source_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="SET NULL"))
    last_session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CodingAttempt(Base):
    """One coding-round problem (CODING_ROUND=1; core/coding). Kept apart from interview sessions,
    turns and scores, so the coding score never mixes into the answer-judge or research tables."""
    __tablename__ = "coding_attempts"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    problem_id: Mapped[str] = mapped_column(String(80))
    language: Mapped[str] = mapped_column(String(20), default="python")
    code: Mapped[str | None] = mapped_column(Text)
    # open -> reviewing -> reviewed | review_failed
    status: Mapped[str] = mapped_column(String(20), default="open")
    sandbox: Mapped[str | None] = mapped_column(String(20))           # docker | subprocess
    run_status: Mapped[str | None] = mapped_column(String(20))        # ok | compile_error | timeout | memory_limit | error
    tests_passed: Mapped[int | None] = mapped_column(Integer)
    tests_total: Mapped[int | None] = mapped_column(Integer)
    results: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    review: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    scores: Mapped[dict[str, Any] | None] = mapped_column(JSON)       # data/coding_rubric.yaml, 1-5 each
    review_prompt_version: Mapped[str | None] = mapped_column(String(50))
    review_model: Mapped[str | None] = mapped_column(String(120))
    elapsed_s: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Inside a live interview (services/coding_live.py). The deadline is the source of truth for the timer.
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    time_limit_s: Mapped[int | None] = mapped_column(Integer)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hints_used: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ended_reason: Mapped[str | None] = mapped_column(String(20))      # submitted | time_up | left
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    live: Mapped[dict[str, Any] | None] = mapped_column(JSON)         # hints, clarifications, think_aloud, checks_sent, ...


class TurnEmotion(Base):
    """Voice emotion estimate of one spoken answer (VOICE_EMOTION=1; services/emotion.py).
    An experimental signal shown on the report, never a score: nothing reads it for scoring or research."""
    __tablename__ = "turn_emotions"
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True)
    label: Mapped[str] = mapped_column(String(20))           # dominant emotion
    indicator: Mapped[str] = mapped_column(String(20))       # calm | nervous | confident
    probs: Mapped[dict[str, float] | None] = mapped_column(JSON)
    indicator_probs: Mapped[dict[str, float] | None] = mapped_column(JSON)
    analysed_s: Mapped[float | None] = mapped_column(Float)
    model: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
