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
  <signals> = eye_contact_pct, posture_score, fidget_index (all optional numbers)

server -> client
  {"type":"turn","turn":{...TurnOut,"persona"},"progress":{asked,total}}
  {"type":"status","stage":"transcribing|thinking"}
  {"type":"partial","stable","tentative"}     live caption of the answer being spoken; `stable` only grows
  {"type":"transcript","text"}                the final transcript (the one that is scored)
  {"type":"say_delta","text"[,"persona"]}  ...  {"type":"say_done"}   (persona: the next question's asker)
  {"type":"retry","message"}                  nothing usable was heard; the same question stays open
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
from ..models import InterviewSession, Turn, User
from ..security import decode_token, limiter
from ..services import emotion, interview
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
                audio, self.audio = bytes(self.audio), bytearray()
                stream = self.take_stream()
                if not audio:
                    await self.send("error", message="No audio arrived. Check the microphone, or type your answer.")
                    return False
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
                    return False
                except Exception as exc:
                    log.warning("transcription failed: %s", exc)
                    await self.send("error", message="Could not transcribe that recording. Try again or type it.")
                    return False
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
                    return False
                text = spoken.text
                await self.send("transcript", text=text)

            await self.send("status", stage="thinking")
            plan = asyncio.create_task(interview.submit_answer(
                db, session, text, words=spoken.words if spoken else None,
                eye_contact_pct=_number(signals.get("eye_contact_pct")),
                posture_score=_number(signals.get("posture_score")),
                fidget_index=_number(signals.get("fidget_index")),
                pitch_variation_st=spoken.pitch_variation_st if spoken else None,
                audio_key=audio_key, acknowledge=False,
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
        if result["done"]:
            await enqueue("build_report", self.session_id)
            await self.done()
            return True
        async with self._send_lock:
            await self.ws.send_json(turn_event(next_turn, result["progress"]))
        return False

    async def end(self) -> None:
        async with SessionLocal() as db:
            session = await interview._locked_session(db, self.session_id)
            if session is not None and session.status == "active":
                await interview.end_early(db, session)
                await enqueue("build_report", self.session_id)
        await self.done()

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
        progress = await _progress(db, session)
        hotwords = await session_hotwords(db, session) if open_turn is not None else None

    live_interview = LiveInterview(ws, session_id, user_id, hotwords)
    try:
        if open_turn is None:
            await live_interview.done()
            await ws.close()
            return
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
            if kind == "answer_end":
                finished = await live_interview.answer(text=None, signals=data)
            elif kind == "text_answer":
                finished = await live_interview.answer(text=str(data.get("text", ""))[:10_000], signals=data)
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
