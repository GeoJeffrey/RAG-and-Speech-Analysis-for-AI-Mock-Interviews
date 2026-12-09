from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field

RoundType = Literal["mixed", "technical", "hr", "stress", "panel"]
RetrievalMode = Literal["hybrid", "none"]
JudgeMode = Literal["rubric", "plain"]
QuestionSource = Literal["generated", "bank"]


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=200)
    consent: bool = Field(description="User accepted the recording and data notice")


class GoogleIn(BaseModel):
    credential: str = Field(min_length=20, max_length=8192, description="The ID token from Google Identity Services")
    consent: bool = Field(default=False, description="Accepted the data notice (needed only for a new account)")


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    target_role: str
    level: str
    study_consent_version: str | None = None


class StudyOut(BaseModel):
    enabled: bool                      # study mode is on: consent is needed before interviews
    consent_version: str
    consent_text: str                  # markdown
    consented: bool                    # this user accepted the current version


class ConsentIn(BaseModel):
    version: str
    agree: bool


class MeUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    target_role: str | None = Field(default=None, max_length=200)
    level: Literal["intern", "fresher", "junior", "mid"] | None = None


class DocumentOut(BaseModel):
    id: uuid.UUID
    kind: str
    filename: str
    status: str
    error: str | None
    skills: list[dict[str, Any]] | None
    created_at: datetime
    preview: str | None = None


class PasteDocumentIn(BaseModel):
    kind: Literal["resume", "jd"]
    title: str = Field(default="Pasted text", max_length=200)
    text: str = Field(min_length=30, max_length=60_000)


class SessionCreateIn(BaseModel):
    resume_id: uuid.UUID
    jd_id: uuid.UUID
    role_title: str = Field(default="", max_length=200)
    round_type: RoundType = "mixed"
    max_questions: int = Field(default=8, ge=3, le=15)
    policy: Literal["adaptive", "fixed"] = "adaptive"
    retrieval_mode: RetrievalMode = "hybrid"
    judge_mode: JudgeMode = "rubric"
    question_source: QuestionSource = "generated"
    include_coding: bool = False    # technical, mixed and panel rounds; ignored in study mode
    coding_language: Literal["python", "javascript"] = "python"


class TurnOut(BaseModel):
    id: int
    seq: int
    skill: str
    question_type: str
    is_followup: bool
    question_text: str
    persona: dict[str, Any] | None = None   # panel round: {id, name, title, voice_hint}


class SessionStartOut(BaseModel):
    session_id: uuid.UUID
    skill_gap: dict[str, Any]
    first_turn: TurnOut


class AnswerIn(BaseModel):
    text: str = Field(max_length=10_000)
    words: list[dict[str, Any]] | None = Field(default=None, description="Optional word timestamps")
    eye_contact_pct: float | None = Field(default=None, ge=0, le=100)
    posture_score: float | None = Field(default=None, ge=0, le=100)
    fidget_index: float | None = Field(default=None, ge=0, le=100)


class AnswerOut(BaseModel):
    done: bool
    next_turn: TurnOut | None
    progress: dict[str, int]
    transcript: str | None = None


class SessionSummary(BaseModel):
    id: uuid.UUID
    role_title: str
    round_type: str
    status: str
    overall_score: float | None
    started_at: datetime
    ended_at: datetime | None
