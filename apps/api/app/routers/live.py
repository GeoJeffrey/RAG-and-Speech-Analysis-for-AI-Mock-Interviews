"""Live spoken interview over a WebSocket.

Browsers cannot set headers on a WebSocket, so the first client message must
be {"type": "auth", "token": "<access token>"}; the socket closes with 4401
(bad token) or 4404 (not your interview) otherwise.

client -> server
  {"type":"auth","token"}                      first message
  <binary>                                     audio chunks of the current answer (webm/opus)
  {"type":"answer_end", <signals>}             the recorded answer is complete
  {"type":"text_answer","text", <signals>}     a typed answer
  {"type":"interrupt"}                         the candidate cut the interviewer off
  {"type":"discard"}                           drop the audio chunks sent so far (recording was unusable)
  {"type":"captions","on":bool}               live captions of the candidate on/off (on by default)
  {"type":"end"}                               end the interview now
  while the coding question is open (technical / mixed / panel, see services/coding_live.py):
  {"type":"coding_code","code","language"}     autosave
  {"type":"coding_run","code","language"}      run the examples only
  {"type":"coding_clarify","text"}             ask the interviewer about the problem
  {"type":"coding_hint"}                       up to two hints
  {"type":"coding_done","code","language"}     "I'm done": submit now
  (a spoken or typed answer then counts as thinking aloud, or as a question; after the review it answers the follow-up)
  <signals> = eye_contact_pct, posture_score, fidget_index (all optional numbers)

server -> client
  {"type":"turn","turn":{...TurnOut,"persona"},"progress":{asked,total}}
  {"type":"status","stage":"transcribing|thinking"}
  {"type":"partial","stable","tentative"}     live caption of the answer being spoken; `stable` only grows
  {"type":"transcript","text"}                the final transcript (the one that is scored)
  {"type":"say_delta","text"[,"persona"]}  ...  {"type":"say_done"}   (persona: the next question's asker)
  {"type":"retry","message"}                  nothing usable was heard; the same question stays open
  {"type":"coding_open","coding":{...snapshot}}  the problem, editor and server clock appear (also on reconnect)
  {"type":"coding_run","result"} / {"type":"coding_state",...} / {"type":"coding_result","result"}
  {"type":"coding_followup","question"}       the review ended with one question: answer it
  {"type":"coding_closed"}                    the problem is gone; the next question follows
  {"type":"done","report_url"}
  {"type":"error","message"}

On each answer the acknowledgement is streamed from the chat model WHILE the
follow-up check and the next question are planned, so the interviewer starts
speaking before the next question is ready.

While an answer is spoken, the audio is transcribed at its pauses in the
background (core/speech/streaming.py), so on answer_end only the tail is left.
Captions come from a smaller model and are never scored.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from core.llm import LLMError

from ..db import SessionLocal
from ..jobs import enqueue
from core.coding import live as clive

from ..models import Document, InterviewSession, Turn, User
from ..security import decode_token, limiter
from ..services import coding_live, emotion, interview
from ..services.speech import DIDNT_CATCH, heard_nothing, session_hotwords, transcribe_answer
from ..services.tracing import attributed
from ..services.storage import storage
from ..settings import get_settings
from .sessions import _turn_out

log = logging.getLogger(__name__)
router = APIRouter(tags=["live"])

AUTH_TIMEOUT_S = 10
MAX_AUDIO_BYTES = 25 * 1024 * 1024
CLOSE_UNAUTHORIZED, CLOSE_NOT_FOUND = 4401, 4404
TICK_S = 1.0             # how often arriving audio is decoded, segmented and captioned

_engine: Any = None      # the speech engine, created on first use; False when unavailable
_warmed = False


def make_engine():
    """The streaming speech engine, or None when faster-whisper is missing or
    WHISPER_STREAMING=0 (then each answer is transcribed in one pass)."""
    global _engine, _warmed
    if os.getenv("WHISPER_STREAMING", "1") == "0":
        return None
    if _engine is None:
        try:
            from core.speech.streaming import whisper_engine

            _engine = whisper_engine()
        except ImportError:
            _engine = False
    if _engine and not _warmed and hasattr(_engine, "warm"):
        _warmed = True   # load both models now, not when the first answer arrives
        asyncio.get_running_loop().run_in_executor(None, _warm, _engine)
    return _engine or None


def _warm(engine) -> None:
    try:
        engine.warm()
    except Exception as exc:
        log.warning("could not load the speech models: %s", exc)


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _number(value: Any, low: float = 0.0, high: float = 100.0) -> float | None:
    """A signal value from the browser, or None if missing or out of range."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if low <= v <= high else None


def turn_event(turn: Turn, progress: dict[str, int]) -> dict[str, Any]:
    return {"type": "turn", "turn": _turn_out(turn).model_dump(), "progress": progress}


async def _progress(db, session: InterviewSession) -> dict[str, int]:
    asked = await db.scalar(select(func.count()).where(Turn.session_id == session.id, Turn.is_followup.is_(False)))
    return {"asked": min(asked or 0, session.max_questions), "total": session.max_questions}


async def _authenticate(ws: WebSocket) -> uuid.UUID | None:
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT_S))
        if first.get("type") != "auth":
            raise ValueError("first message must be auth")
        return decode_token(str(first.get("token", "")), "access")
    except WebSocketDisconnect:
        return None
    except (asyncio.TimeoutError, ValueError, KeyError, TypeError, HTTPException):
        await ws.close(CLOSE_UNAUTHORIZED, "Sign in again.")
        return None


class LiveInterview:
    def __init__(self, ws: WebSocket, session_id: uuid.UUID, user_id: uuid.UUID,
                 hotwords: str | None = None) -> None:
        self.ws, self.session_id, self.user_id = ws, session_id, user_id
        self.audio = bytearray()
        self.hotwords = hotwords
        self.captions = True
        self.stream = None          # StreamingTranscriber for the answer being spoken
        self._ticker: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._timer: asyncio.Task | None = None
        self._coding_lock = asyncio.Lock()     # the timer and "I'm done" can both try to submit
        self._said_checks: set[str] = set()    # time checks already spoken on this connection (a slow request can overwrite the stored list)

    async def send(self, kind: str, **fields: Any) -> None:
        async with self._send_lock:   # captions are sent from a background task too
            await self.ws.send_json({"type": kind, **fields})

    # ── audio while the candidate talks ─────────────────────────────────────
    def add_audio(self, chunk: bytes) -> None:
        self.audio.extend(chunk)
        if self.stream is None and len(self.audio) == len(chunk):   # first chunk of an answer
            engine = make_engine()
            if engine is not None:
                from core.speech.streaming import StreamingTranscriber

                self.stream = StreamingTranscriber(engine, hotwords=self.hotwords, on_partial=self._partial,
                                                   partials=self.captions)
                self._ticker = asyncio.create_task(self._tick(self.stream))
        if self.stream is not None:
            self.stream.feed(chunk)

    async def _tick(self, stream) -> None:
        while not stream.closed:
            await asyncio.sleep(TICK_S)
            try:
                await stream.step()
            except Exception as exc:   # the final pass still works from the whole recording
                log.warning("live transcription step failed: %s", exc)

    async def _partial(self, stable: str, tentative: str) -> None:
        if self.captions:
            await self.send("partial", stable=stable, tentative=tentative)

    def set_captions(self, on: bool) -> None:
        self.captions = on
        if self.stream is not None:
            self.stream.partials = on

    def take_stream(self):
        """Stop the background work and hand over the stream (or None)."""
        stream, self.stream = self.stream, None
        if self._ticker is not None:
            self._ticker.cancel()
            self._ticker = None
        if stream is not None:
            stream.closed = True
        return stream

    def drop_audio(self) -> None:
        self.audio.clear()
        self.take_stream()

    async def done(self) -> None:
        await self.send("done", report_url=f"/sessions/{self.session_id}/report")

    async def _hear(self):
        """Transcribe the recorded answer: (text, spoken, audio_key), or None when nothing usable (already told the
        browser why)."""
        audio, self.audio = bytes(self.audio), bytearray()
        stream = self.take_stream()
        if not audio:
            await self.send("error", message="No audio arrived. Check the microphone, or type your answer.")
            return None
        await self.send("status", stage="transcribing")
        audio_key = storage.save(audio, ".webm", prefix=f"{self.user_id}/audio/{self.session_id}")
        try:
            try:
                spoken = await transcribe_answer(str(storage.path(audio_key)), stream=stream,
                                                 hotwords=self.hotwords)
            except ImportError:
                raise
            except Exception as exc:
                if stream is None:
                    raise
                log.warning("segmented transcription failed (%s); one pass over the recording", exc)
                spoken = await transcribe_answer(str(storage.path(audio_key)), hotwords=self.hotwords)
        except ImportError:
            await self.send("error", message="Speech-to-text is not installed on the server; type your answer.")
            return None
        except Exception as exc:
            log.warning("transcription failed: %s", exc)
            await self.send("error", message="Could not transcribe that recording. Try again or type it.")
            return None
        log.info("answer audio: %d bytes, %.1f s, peak %.4f, %d words; %d segment(s), final transcript "
                 "%d ms after answer_end, real-time factor %s%s",
                 len(audio), spoken.duration_s, spoken.peak, len(spoken.words), spoken.segments,
                 spoken.transcribe_ms, spoken.real_time_factor,
                 f", fell back to one pass: {spoken.fell_back}" if spoken.fell_back else "")
        if heard_nothing(spoken):
            # Silence or a stray word: keep the same question open instead of
            # submitting an empty answer (e.g. a microphone muted in Windows).
            storage.delete(audio_key)
            await self.send("retry", message=DIDNT_CATCH)
            return None
        text = spoken.text
        await self.send("transcript", text=text)
        return text, spoken, audio_key


    # ── one answer ──────────────────────────────────────────────────────────
    async def answer(self, *, text: str | None, signals: dict[str, Any]) -> bool:
        """Handle a typed (text) or recorded (self.audio) answer. Returns True
        when the interview is over."""
        started = time.perf_counter()
        if text is not None and not text.strip():
            await self.send("error", message="Type an answer first.")
            return False
        try:
            limiter.check(f"llm:{self.user_id}", get_settings().llm_rate_per_minute)
        except HTTPException as exc:
            await self.send("error", message=str(exc.detail))
            return False

        async with SessionLocal() as db:
            session = await interview._locked_session(db, self.session_id)
            if session is None or session.status != "active":
                await self.done()
                return True
            open_turn = await interview.current_turn(db, self.session_id)
            if open_turn is None:
                await self.send("error", message="There is no open question in this interview.")
                return False

            spoken, audio_key = None, None
            if text is None:
                heard = await self._hear()
                if heard is None:
                    return False
                text, spoken, audio_key = heard

            await self.send("status", stage="thinking")
            plan = asyncio.create_task(interview.submit_answer(
                db, session, text, words=spoken.words if spoken else None,
                eye_contact_pct=_number(signals.get("eye_contact_pct")),
                posture_score=_number(signals.get("posture_score")),
                fidget_index=_number(signals.get("fidget_index")),
                pitch_variation_st=spoken.pitch_variation_st if spoken else None,
                audio_key=audio_key, acknowledge=False, allow_coding=True,
            ))
            first_say_ms: int | None = None
            ack = ""
            try:
                try:
                    with attributed(user_id=self.user_id, session_id=self.session_id, turn_id=open_turn.id):
                        async for piece in interview.acknowledge(session.round_type, open_turn.question_text, text,
                                                                    open_turn.persona):
                            first_say_ms = first_say_ms or _ms_since(started)
                            ack += piece
                            await self.send("say_delta", text=piece)
                except LLMError as exc:
                    log.warning("acknowledgement stream failed: %s", exc)
                if first_say_ms is None:   # model down: still say something
                    first_say_ms = _ms_since(started)
                    await self.send("say_delta", text="Thank you.")
                elif not re.search(r"[.!?][\"”’)]*\s*$", ack):
                    # Cut off by max_tokens: close the sentence so the speaker finishes it
                    # before the next question starts.
                    await self.send("say_delta", text="…")
                result = await plan
            finally:
                if not plan.done():   # client went away mid-turn: let the DB work finish cleanly
                    await asyncio.gather(plan, return_exceptions=True)

            next_turn: Turn | None = result["next_turn"]
            coding: dict[str, Any] | None = None
            if result.get("coding_due"):
                coding = await self._start_coding(db, session)
                await self.say(" " + clive.intro_text(coding["limit_s"]), persona=self._persona(session), done=False)
            else:
                # Acknowledgement, then a transition, then the question: all spoken and captioned.
                await self.send("say_delta", text=" " + interview.transition_for(next_turn))
                if next_turn is not None:   # tagged with who asks it, so a panel switches voice here
                    await self.send("say_delta", text=" " + next_turn.question_text,
                                    persona=_turn_out(next_turn).persona)
            await self.send("say_done")
            await interview.record_latency(db, result["answered_turn_id"], first_say_ms=first_say_ms,
                                           transcribe_ms=spoken.transcribe_ms if spoken else None,
                                           turn_ms=_ms_since(started))
            log.info("live turn %s: transcribe %s ms, first word %s ms, total %s ms", result["answered_turn_id"],
                     spoken.transcribe_ms if spoken else "-", first_say_ms, _ms_since(started))

        await enqueue("score_turn", result["answered_turn_id"])
        await emotion.after_answer(result["answered_turn_id"])   # no-op unless VOICE_EMOTION=1
        if coding is not None:
            await self.send("coding_open", coding=coding)
            self.start_timer()
            return False
        if result["done"]:
            await enqueue("build_report", self.session_id)
            await self.done()
            return True
        async with self._send_lock:
            await self.ws.send_json(turn_event(next_turn, result["progress"]))
        return False

    # ── the coding question ─────────────────────────────────────────────────
    def _persona(self, session: InterviewSession) -> dict[str, Any] | None:
        from core.interviewer.personas import get_persona

        p = get_persona(coding_live.persona_id(session))
        return p.public() if p else None

    async def say(self, text: str, persona: dict[str, Any] | None = None, done: bool = True) -> None:
        """The interviewer speaks (spoken and captioned like every other line)."""
        fields: dict[str, Any] = {"text": text}
        if persona:
            fields["persona"] = persona
        await self.send("say_delta", **fields)
        if done:
            await self.send("say_done")

    async def _start_coding(self, db, session: InterviewSession) -> dict[str, Any]:
        user = await db.get(User, self.user_id)
        jd = await db.get(Document, session.jd_id)
        resume = await db.get(Document, session.resume_id)
        attempt = await coding_live.start(db, session, user, f"{session.role_title}\n{(jd.markdown if jd else '')}",
                                          resume.markdown if resume else "")
        await db.commit()
        return coding_live.snapshot(attempt, session)

    def start_timer(self) -> None:
        if self._timer is None or self._timer.done():
            self._timer = asyncio.create_task(self._coding_clock())

    def stop_timer(self) -> None:
        if self._timer is not None and not self._timer.done() and self._timer is not asyncio.current_task():
            self._timer.cancel()
        self._timer = None

    async def _coding_clock(self) -> None:
        """Server-side clock: spoken time checks, the quiet-too-long prompt, and the automatic submit at the deadline.
        Everything is derived from the stored deadline, so a refresh or a reconnect changes nothing."""
        try:
            while True:
                await asyncio.sleep(1.0)
                async with SessionLocal() as db:
                    session = await db.get(InterviewSession, self.session_id)
                    attempt = await coding_live.current(db, session) if session else None
                    if attempt is None or attempt.status != "open" or session.status != "active":
                        return
                    t = coding_live.timing(attempt)
                    sent = coding_live.live(attempt).get("checks_sent", [])
                    persona = self._persona(session)
                    if t.expired:
                        pass
                    else:
                        for name, at in clive.time_checks(t.limit_s):
                            if t.elapsed_s >= at and name not in sent and name not in self._said_checks:
                                self._said_checks.add(name)
                                await coding_live.mark_check(db, attempt, name)
                                await db.commit()
                                await self.say(clive.time_check_text(name, t.limit_s), persona)
                                break
                        else:
                            if coding_live.silent(attempt, get_settings().coding_silence_s):
                                await coding_live.mark_silence_prompt(db, attempt)
                                await db.commit()
                                await self.say(clive.SILENCE_PROMPT, persona)
                        continue
                await self.finish_coding("timeup")
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("coding clock failed for session %s", self.session_id)

    async def finish_coding(self, reason: str, code: str | None = None, language: str | None = None) -> None:
        """Submit, test in the sandbox, speak the review, then ask its one follow-up or move on."""
        async with self._coding_lock:
            async with SessionLocal() as db:
                session = await interview._locked_session(db, self.session_id)
                attempt = await coding_live.current(db, session) if session else None
                if attempt is None or attempt.status != "open":
                    return
                persona = self._persona(session)
                await self.say(clive.TIMES_UP if reason == "timeup" else clive.SUBMITTED, persona)
                await self.send("coding_state", stage="submitting")
                out = await coding_live.finish(db, session, attempt, "time_up" if reason == "timeup" else "submitted",
                                               code=code, language=language)
                if out is None:
                    return
                if out["review_pending"]:
                    await enqueue("review_coding_attempt", out["attempt_id"])
                await self.send("coding_result", result={k: out[k] for k in
                                ("passed", "total", "run_status", "sandbox", "elapsed_s", "cases")})
                await self.say(out["spoken"] + (" " + out["followup"] if out["followup"] else ""), persona)
                if out["followup"]:
                    await self.send("coding_followup", question=out["followup"])
                    return
            await self.after_coding()

    async def after_coding(self) -> None:
        """The coding question is over: the problem leaves the screen and the next spoken question follows."""
        self.stop_timer()
        async with SessionLocal() as db:
            session = await interview._locked_session(db, self.session_id)
            if session is None or session.status != "active":
                return
            result = await interview.plan_after_coding(db, session)
        next_turn = result["next_turn"]
        await self.send("coding_closed")
        await self.say(clive.MOVE_ON + (" " + next_turn.question_text if next_turn else ""),
                       _turn_out(next_turn).persona if next_turn else None)
        if result["done"]:
            await enqueue("build_report", self.session_id)
            await self.done()
            return
        async with self._send_lock:
            await self.ws.send_json(turn_event(next_turn, result["progress"]))

    async def coding_message(self, kind: str, data: dict[str, Any]) -> bool:
        """Handle a coding_* message. Returns True when the interview ended."""
        async with SessionLocal() as db:
            session = await db.get(InterviewSession, self.session_id)
            attempt = await coding_live.current(db, session) if session else None
            if attempt is None or session.coding_stage != "active" or attempt.status != "open":
                await self.send("error", message="There is no open coding question.")
                return False
            persona = self._persona(session)
            code, language = str(data.get("code", "")), data.get("language")
            if kind == "coding_code":
                await coding_live.save_code(db, attempt, code, language)
                await db.commit()
            elif kind == "coding_run":
                try:
                    limiter.check(f"code:{self.user_id}", get_settings().coding_runs_per_minute)
                except HTTPException as exc:
                    await self.send("error", message=str(exc.detail))
                    return False
                await self.send("coding_state", stage="running")
                result = await coding_live.run_examples(db, attempt, code, language or attempt.language)
                await db.commit()
                await self.send("coding_run", result=result)
            elif kind == "coding_clarify":
                question = str(data.get("text", "")).strip()[:500]
                if question:
                    await self.send("coding_state", stage="thinking")
                    await self.say(await self._clarify(db, attempt, question), persona)
            elif kind == "coding_hint":
                await self.send("coding_state", stage="thinking")
                text, given = await coding_live.hint(db, attempt)
                await db.commit()
                await self.say(text, persona)
                await self.send("coding_state", stage="open", hints_used=attempt.hints_used or 0)
        if kind == "coding_done":
            await self.finish_coding("submitted", code=str(data.get("code", "")), language=data.get("language"))
        return False

    async def _clarify(self, db, attempt, question: str) -> str:
        reply = await coding_live.clarify(db, attempt, question)
        await db.commit()
        return reply

    async def coding_talk(self, text: str | None) -> bool:
        """A spoken (or typed in the answer box) message while the coding stage is open: a question to the
        interviewer, thinking aloud (kept for the review), or the answer to the review's follow-up."""
        if text is None:
            heard = await self._hear()
            if heard is None:
                return False
            text = heard[0]
        text = text.strip()
        if not text:
            return False
        async with SessionLocal() as db:
            session = await db.get(InterviewSession, self.session_id)
            attempt = await coding_live.current(db, session) if session else None
            if attempt is None:
                return False
            persona = self._persona(session)
            if session.coding_stage == "review":
                await coding_live.answer_followup(db, session, attempt, text)
                follow_up = True
            else:
                follow_up = False
                if clive.is_clarifying_question(text):
                    await self.send("coding_state", stage="thinking")
                    await self.say(await self._clarify(db, attempt, text), persona)
                else:
                    await coding_live.add_think_aloud(db, attempt, text)
                    await db.commit()
        if follow_up:
            await self.after_coding()
        return False

    async def resume_coding(self, session: InterviewSession) -> bool:
        """The browser (re)connected while a coding stage was open: put the screen back. True if the interview
        went on without it."""
        async with SessionLocal() as db:
            session = await db.get(InterviewSession, self.session_id)
            attempt = await coding_live.current(db, session) if session else None
            stage = session.coding_stage if session else "none"
            if attempt is not None and stage == "active":
                snap = coding_live.snapshot(attempt, session)
            elif attempt is not None and stage == "review":
                question = coding_live.live(attempt).get("followup_question")
                snap = None
            else:
                snap, question = None, None
        if snap is not None:
            await self.send("coding_open", coding=snap)
            self.start_timer()
        elif stage == "review":
            await self.send("coding_followup", question=question)
        else:
            await self.after_coding()   # stage "done" but the next question was never asked
        return True

    async def end(self) -> None:
        async with SessionLocal() as db:
            session = await interview._locked_session(db, self.session_id)
            if session is not None and session.status == "active":
                self.stop_timer()
                review_job = await coding_live.close_open(db, session)
                if review_job:
                    await enqueue("review_coding_attempt", review_job)
                await interview.end_early(db, session)
                await enqueue("build_report", self.session_id)
        await self.done()

    async def coding_stage_open(self) -> bool:
        async with SessionLocal() as db:
            stage = await db.scalar(select(InterviewSession.coding_stage).where(InterviewSession.id == self.session_id))
        return stage in ("active", "review")

    async def interrupt(self) -> None:
        """The candidate talked over the question being asked: flag that turn."""
        async with SessionLocal() as db:
            open_turn = await interview.current_turn(db, self.session_id)
            if open_turn is not None:
                open_turn.interrupted = True
                await db.commit()
        log.info("candidate interrupted the interviewer in session %s", self.session_id)


@router.websocket("/sessions/{session_id}/live")
async def live(ws: WebSocket, session_id: uuid.UUID) -> None:
    await ws.accept()
    user_id = await _authenticate(ws)
    if user_id is None:
        return
    async with SessionLocal() as db:
        user = await db.get(User, user_id)
        session = await db.get(InterviewSession, session_id)
        if user is None:
            await ws.close(CLOSE_UNAUTHORIZED, "Account no longer exists.")
            return
        if session is None or session.user_id != user_id:
            await ws.close(CLOSE_NOT_FOUND, "Interview not found.")
            return
        open_turn = await interview.current_turn(db, session_id) if session.status == "active" else None
        coding_open = session.status == "active" and open_turn is None and session.coding_stage in ("active", "review", "done") \
            and session.include_coding
        progress = await _progress(db, session)
        hotwords = await session_hotwords(db, session) if open_turn is not None else None

    live_interview = LiveInterview(ws, session_id, user_id, hotwords)
    try:
        if coding_open:
            make_engine()
            await live_interview.resume_coding(session)
        elif open_turn is None:
            await live_interview.done()
            await ws.close()
            return
        else:
            make_engine()   # starts loading the speech models while the first question is read out
            await ws.send_json(turn_event(open_turn, progress))
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes") is not None:
                if len(live_interview.audio) + len(message["bytes"]) > MAX_AUDIO_BYTES:
                    live_interview.drop_audio()
                    await live_interview.send("error", message="That answer is too long to record; please keep it under a few minutes.")
                    continue
                live_interview.add_audio(message["bytes"])
                continue
            try:
                data = json.loads(message.get("text") or "")
                kind = data["type"]
            except (ValueError, KeyError, TypeError):
                await live_interview.send("error", message="Unreadable message.")
                continue
            coding_now = await live_interview.coding_stage_open()
            if kind.startswith("coding_"):
                finished = await live_interview.coding_message(kind, data)
            elif kind == "answer_end":
                finished = await (live_interview.coding_talk(None) if coding_now
                                  else live_interview.answer(text=None, signals=data))
            elif kind == "text_answer":
                finished = await (live_interview.coding_talk(str(data.get("text", ""))[:10_000]) if coding_now
                                  else live_interview.answer(text=str(data.get("text", ""))[:10_000], signals=data))
            elif kind == "discard":
                live_interview.drop_audio()
                continue
            elif kind == "captions":
                live_interview.set_captions(bool(data.get("on", True)))
                continue
            elif kind == "interrupt":
                await live_interview.interrupt()
                continue
            elif kind == "end":
                await live_interview.end()
                finished = True
            else:
                await live_interview.send("error", message=f"Unknown message type {kind!r}.")
                continue
            if finished:
                await ws.close()
                return
    except WebSocketDisconnect:
        return
    finally:
        live_interview.take_stream()
        live_interview.stop_timer()
