"""Live interview over the WebSocket (apps/api/app/routers/live.py), against
the fake model. Skipped when the API dependencies are not installed."""
import os
import re
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("aiosqlite")

from starlette.websockets import WebSocketDisconnect  # noqa: E402

from .fakes import ACK_REPLY, fake_model, fake_stream  # noqa: E402

LAST_QUESTION = "That was the last question. Thank you, I'll put your feedback together now."
from .test_api_flow import JD, RESUME  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

ANSWER = "I designed the schema, wrote the FastAPI endpoints and added tests for the caching layer."


class _Transport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def post(self, url, headers, body, timeout):
        self.calls.append((url, body))
        return fake_model(url, body)

    async def stream(self, url, headers, body, timeout):
        self.calls.append((url, body))
        for line in fake_stream(url, body):
            yield line


@pytest.fixture
def api(tmp_path, monkeypatch):
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ.pop("REDIS_URL", None)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]

    from core.llm import LLMClient, load_config

    import app.services.llm as llm_service
    transport = _Transport()
    llm_service.get_llm.cache_clear()
    monkeypatch.setattr(llm_service, "LLMClient", lambda cfg: LLMClient(load_config(env={}), transport=transport))

    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as tc:
        yield tc, transport


def _start(tc, email="live@example.com", **create):
    r = tc.post("/auth/register", json={"email": email, "password": "password123", "consent": True})
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    resume = tc.post("/documents/text", headers=headers, json={"kind": "resume", "text": RESUME}).json()
    jd = tc.post("/documents/text", headers=headers, json={"kind": "jd", "text": JD}).json()
    for doc in (resume, jd):
        for _ in range(50):
            if tc.get(f"/documents/{doc['id']}", headers=headers).json()["status"] == "ready":
                break
            time.sleep(0.1)
    r = tc.post("/sessions", headers=headers,
                json={"resume_id": resume["id"], "jd_id": jd["id"], "max_questions": 3, **create})
    assert r.status_code == 201, r.text
    return token, headers, r.json()["session_id"]


def _until(ws, *kinds):
    """Receive events until one of `kinds`; return (that event, everything before it)."""
    seen = []
    while True:
        event = ws.receive_json()
        if event["type"] in kinds:
            return event, seen
        assert event["type"] != "error", event
        seen.append(event)


def _wait_for_report(tc, headers, sid):
    for _ in range(100):
        report = tc.get(f"/sessions/{sid}/report", headers=headers).json()
        if report["status"] == "completed":
            return report
        time.sleep(0.1)
    raise AssertionError("report never completed")


def test_auth_is_required_and_checked(api):
    tc, _ = api
    token, _, sid = _start(tc)
    other, _, _ = _start(tc, email="other@example.com")

    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": "not-a-token"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "text_answer", "text": "skipping auth"})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:   # someone else's interview
        ws.send_json({"type": "auth", "token": other})
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4404


def test_text_answers_run_the_interview_to_the_report(api):
    tc, transport = api
    token, headers, sid = _start(tc)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        event, _ = _until(ws, "turn")
        assert event["turn"]["question_text"] and "persona" in event["turn"]
        assert event["progress"] == {"asked": 1, "total": 3}

        turns = 0
        while True:
            ws.send_json({"type": "text_answer", "text": ANSWER, "eye_contact_pct": 72, "posture_score": 81.5,
                          "fidget_index": 12, "unknown_field": "ignored"})
            event, before = _until(ws, "turn", "done")
            kinds = [e["type"] for e in before]
            assert kinds[0] == "status" and before[0]["stage"] == "thinking"
            said = "".join(e["text"] for e in before if e["type"] == "say_delta")
            assert said.startswith(ACK_REPLY)                    # the streamed acknowledgement comes first
            assert kinds[-1] == "say_done"
            assert kinds.count("say_delta") > 2                  # streamed in pieces, not one blob
            turns += 1
            if event["type"] == "done":
                assert event["report_url"] == f"/sessions/{sid}/report"
                assert said == f"{ACK_REPLY} {LAST_QUESTION}"     # no next question: the acknowledgement, then a goodbye
                break
            # acknowledgement, then a transition, then the question
            turn = event["turn"]
            assert said.startswith(f"{ACK_REPLY} ") and said.endswith(f" {turn['question_text']}")
            assert re.search(r"Let's (move on to|talk about) .+\.|I'd like to ask a little more", said)
            assert not event["turn"]["question_text"].startswith("Thanks for walking me through that.")
            assert turns <= 6

    report = _wait_for_report(tc, headers, sid)
    assert report["overall"] == 75.0 and len(report["turns"]) == turns
    assert all(t["signals"]["eye_contact_pct"] == 72 for t in report["turns"])
    assert all((t["signals"]["posture_score"], t["signals"]["fidget_index"]) == (81.5, 12) for t in report["turns"])
    speech = report["report"]["speech"]
    assert (speech["eye_contact_pct"], speech["posture_score"], speech["fidget_index"]) == (72, 81.5, 12)

    acks = [b for _, b in transport.calls if "messages" in b and "acknowledges what they said" in b["messages"][0]["content"]]
    assert len(acks) == turns and all(b["stream"] for b in acks)

    from sqlalchemy import select

    import asyncio
    from app.db import SessionLocal
    from app.models import Turn

    async def latency():
        async with SessionLocal() as db:
            return (await db.execute(select(Turn.first_say_ms, Turn.turn_ms))).all()
    rows = asyncio.run(latency())
    assert rows and all(first is not None and total is not None and first <= total for first, total in rows)

    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:   # a finished interview just says done
        ws.send_json({"type": "auth", "token": token})
        assert ws.receive_json()["type"] == "done"


def test_recorded_answer_is_transcribed_then_answered(api, monkeypatch):
    tc, _ = api
    token, headers, sid = _start(tc)
    import app.routers.live as live
    from app.services.speech import SpokenAnswer

    received = {}

    async def fake_transcribe(path, **_):
        received["bytes"] = Path(path).read_bytes()
        return SpokenAnswer(text=ANSWER, words=[{"word": "I", "start": 0.0, "end": 0.2},
                                                {"word": "designed", "start": 0.2, "end": 0.7}],
                            pitch_variation_st=2.5, transcribe_ms=850)

    monkeypatch.setattr(live, "transcribe_answer", fake_transcribe)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        _until(ws, "turn")
        ws.send_json({"type": "answer_end"})                       # nothing recorded yet
        assert ws.receive_json() == {"type": "error",
                                     "message": "No audio arrived. Check the microphone, or type your answer."}
        ws.send_bytes(b"\x1aE\xdf\xa3 webm header")
        ws.send_bytes(b" chunk two")
        ws.send_json({"type": "answer_end", "eye_contact_pct": 55, "posture_score": 150})   # 150: out of range
        event, before = _until(ws, "turn", "done")
        assert [e.get("stage") for e in before if e["type"] == "status"] == ["transcribing", "thinking"]
        assert {"type": "transcript", "text": ANSWER} in before
        ws.send_json({"type": "end"})
        _until(ws, "done")

    assert received["bytes"] == b"\x1aE\xdf\xa3 webm header chunk two"
    report = _wait_for_report(tc, headers, sid)
    first = report["turns"][0]
    assert first["answer"] == ANSWER and first["signals"]["eye_contact_pct"] == 55
    assert first["signals"]["posture_score"] is None                                   # dropped, not stored


def test_interrupt_flags_the_question_being_asked(api):
    tc, _ = api
    token, headers, sid = _start(tc)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        _until(ws, "turn")
        ws.send_json({"type": "interrupt"})            # talked over the first question
        ws.send_json({"type": "text_answer", "text": ANSWER})
        _until(ws, "turn")
        ws.send_json({"type": "text_answer", "text": ANSWER})   # second question heard out
        _until(ws, "turn", "done")
        ws.send_json({"type": "end"})
        _until(ws, "done")
    report = _wait_for_report(tc, headers, sid)
    assert [t["interrupted"] for t in report["turns"]] == [True, False]


def test_panel_round_alternates_interviewers_by_question_type(api):
    tc, transport = api
    token, headers, sid = _start(tc, round_type="panel")
    events = []
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        event, _ = _until(ws, "turn")
        events.append(event)
        while True:
            ws.send_json({"type": "text_answer", "text": ANSWER})
            event, _ = _until(ws, "turn", "done")
            if event["type"] == "done":
                break
            events.append(event)

    asked = [(e["turn"]["question_type"], e["turn"]["persona"]["id"]) for e in events]
    assert asked[0] == ("behavioural", "arjun")                 # the policy opens with a behavioural question
    assert any(who == "priya" for _, who in asked)              # ... and the technical lead takes the rest
    for qtype, who in asked:
        assert who == ("arjun" if qtype == "behavioural" else "priya")
    assert events[0]["turn"]["persona"]["name"] == "Arjun Mehta" and events[0]["turn"]["persona"]["voice_hint"]
    state = tc.get(f"/sessions/{sid}", headers=headers).json()
    assert [p["id"] for p in state["interviewers"]] == ["priya", "arjun"] and state["started_at"]

    report = _wait_for_report(tc, headers, sid)
    assert [t["persona"]["id"] for t in report["turns"]] == [who for _, who in asked]

    # Each interviewer's style reaches the question writer and the acknowledgement.
    prompts = [b["messages"] for _, b in transport.calls if "messages" in b]
    writer = [m[1]["content"] for m in prompts if "You write interview questions" in m[0]["content"]]
    assert any("Interview style: Arjun, an HR manager" in p for p in writer)
    assert any("Interview style: Priya, a technical lead" in p for p in writer)
    acks = [m[0]["content"] for m in prompts if "acknowledges what they said" in m[0]["content"]]
    assert any("Arjun, an HR manager" in a for a in acks)


def test_http_answer_stores_camera_signals(api):
    tc, _ = api
    _, headers, sid = _start(tc)
    r = tc.post(f"/sessions/{sid}/answer", headers=headers,
                json={"text": ANSWER, "eye_contact_pct": 64, "posture_score": 70, "fidget_index": 33})
    assert r.status_code == 200, r.text
    bad = tc.post(f"/sessions/{sid}/answer", headers=headers, json={"text": ANSWER, "posture_score": 101})
    assert bad.status_code == 422
    tc.post(f"/sessions/{sid}/end", headers=headers)
    report = _wait_for_report(tc, headers, sid)
    signals = report["turns"][0]["signals"]
    assert (signals["eye_contact_pct"], signals["posture_score"], signals["fidget_index"]) == (64, 70, 33)


def test_model_calls_are_recorded_and_attributed(api):
    tc, _ = api
    token, headers, sid = _start(tc)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        first, _ = _until(ws, "turn")
        ws.send_json({"type": "text_answer", "text": ANSWER})
        _until(ws, "turn", "done")
        ws.send_json({"type": "end"})
        _until(ws, "done")
    _wait_for_report(tc, headers, sid)

    import app.services.tracing as tracing
    tc.portal.call(tracing.flush)

    import asyncio
    import uuid

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import ModelCall

    async def rows():
        async with SessionLocal() as db:
            return (await db.execute(select(ModelCall))).scalars().all()
    calls = asyncio.run(rows())
    session_calls = [c for c in calls if c.session_id == uuid.UUID(sid)]
    roles = {c.role for c in session_calls}
    assert {"qgen", "chat", "judge", "embed"} <= roles
    answered = first["turn"]["id"]
    acks = [c for c in session_calls if c.role == "chat" and c.turn_id == answered]
    assert acks and all(c.prompt_tokens == 10 and c.completion_tokens == 5 for c in acks)
    assert any(c.role == "judge" and c.turn_id == answered for c in session_calls)        # scoring
    assert any(c.role == "judge" and c.turn_id is None for c in session_calls)           # the report narrative
    assert all(c.cost_usd == 0.0 and c.ok for c in session_calls)                       # local models are free
    assert any(c.session_id is None and c.role == "embed" and c.user_id for c in calls)  # document ingestion

    report = tc.get(f"/sessions/{sid}/report", headers=headers).json()
    usage, latency = report["usage"], report["latency"]
    assert usage["calls"] == len(session_calls) and usage["cost_usd"] == 0 and usage["cost_complete"]
    assert usage["prompt_tokens"] == sum(c.prompt_tokens or 0 for c in session_calls)
    assert latency["turns"] == 1 and latency["median_ms"] is not None and latency["first_word_median_ms"] is not None

    total = tc.get("/models/usage", headers=headers).json()
    assert total["sessions"] == 1 and total["calls"] == len([c for c in calls if c.user_id == session_calls[0].user_id])
    assert "chat" in tc.get("/models", headers=headers).json()     # the settings model table is unchanged


def test_a_cut_off_acknowledgement_is_closed_before_the_next_question(api, monkeypatch):
    tc, _ = api
    token, _, sid = _start(tc)
    from app.services import interview

    async def rambling(*args, **kwargs):
        for piece in ["You profiled the slow ", "endpoint and then carefully"]:   # stopped by max_tokens
            yield piece

    monkeypatch.setattr(interview, "acknowledge", rambling)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        _until(ws, "turn")
        ws.send_json({"type": "text_answer", "text": ANSWER})
        event, before = _until(ws, "turn")
    said = "".join(e["text"] for e in before if e["type"] == "say_delta")
    assert said.startswith("You profiled the slow endpoint and then carefully… ")
    assert said.endswith(f" {event['turn']['question_text']}")


def test_heard_nothing_rules():
    from app.services.speech import SpokenAnswer, heard_nothing
    assert heard_nothing(SpokenAnswer(text="", peak=0.5))
    assert heard_nothing(SpokenAnswer(text="you", peak=0.5))                     # Whisper's usual guess in silence
    assert heard_nothing(SpokenAnswer(text="Thank you.", peak=0.0008))            # muted microphone: silent audio
    assert heard_nothing(SpokenAnswer(text="... ?", peak=0.5))
    assert not heard_nothing(SpokenAnswer(text="I used Redis caching.", peak=0.3))


def test_silent_recording_gets_a_retry_and_keeps_the_question_open(api, monkeypatch):
    tc, _ = api
    token, headers, sid = _start(tc)
    import app.routers.live as live
    from app.services.speech import SpokenAnswer

    replies = iter([SpokenAnswer(text="", peak=0.0009, duration_s=6.3),                 # muted mic
                    SpokenAnswer(text="you", peak=0.2, duration_s=1.0),                  # a stray word
                    SpokenAnswer(text=ANSWER, peak=0.4, duration_s=8.0, transcribe_ms=900)])
    saved = []

    async def fake_transcribe(path, **_):
        saved.append(Path(path))
        return next(replies)

    monkeypatch.setattr(live, "transcribe_answer", fake_transcribe)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        first, _ = _until(ws, "turn")
        for _ in range(2):
            ws.send_bytes(b"\x1aE\xdf\xa3 audio")
            ws.send_json({"type": "answer_end"})
            assert ws.receive_json() == {"type": "status", "stage": "transcribing"}
            assert ws.receive_json() == {"type": "retry", "message": "I didn't catch that — check your mic and try again."}
        assert not any(p.exists() for p in saved)                 # the unusable recordings are not kept

        ws.send_bytes(b"chunk that the browser decided not to send")
        ws.send_json({"type": "discard"})                         # e.g. recording under half a second
        ws.send_bytes(b"\x1aE\xdf\xa3 real answer")
        ws.send_json({"type": "answer_end"})
        event, before = _until(ws, "turn", "done")
        assert {"type": "transcript", "text": ANSWER} in before
        assert event["turn"]["id"] != first["turn"]["id"]
        ws.send_json({"type": "end"})
        _until(ws, "done")
    assert saved[-1].read_bytes() == b"\x1aE\xdf\xa3 real answer"   # the discarded chunk was dropped
    report = _wait_for_report(tc, headers, sid)
    assert report["turns"][0]["question"] == first["turn"]["question_text"]   # the same question was answered
    assert report["turns"][0]["answer"] == ANSWER


def test_http_audio_answer_with_silence_is_a_422(api, monkeypatch):
    tc, _ = api
    _, headers, sid = _start(tc)
    import app.routers.sessions as sessions_router
    from app.services.speech import SpokenAnswer

    async def silent(path, **_):
        return SpokenAnswer(text="", peak=0.0005, duration_s=5.0)

    monkeypatch.setattr(sessions_router, "transcribe_answer", silent)
    r = tc.post(f"/sessions/{sid}/answer/audio", headers=headers,
                files={"audio": ("answer.webm", b"\x1aE\xdf\xa3 silence", "audio/webm")})
    assert r.status_code == 422 and r.json()["detail"] == "I didn't catch that — check your mic and try again."
    state = tc.get(f"/sessions/{sid}", headers=headers).json()
    assert state["open_turn"] is not None and not any(t["answer_text"] for t in state["turns"])


# ── live transcription while the answer is spoken ─────────────────────────────
def _stream_answer(ws, pattern: str, every: int = 10, pause: float = 0.06):
    for i in range(0, len(pattern), every):
        ws.send_bytes(pattern[i:i + every].encode())
        time.sleep(pause)


def _fake_streaming(monkeypatch, engine):
    import app.routers.live as live

    monkeypatch.setattr(live, "make_engine", lambda: engine)
    monkeypatch.setattr(live, "TICK_S", 0.02)
    return live


def test_spoken_answer_gets_live_captions_and_a_joined_final_transcript(api, monkeypatch):
    from .fake_whisper import FakeEngine
    from .test_streaming import PATTERN, SCRIPT, WORDS

    tc, _ = api
    token, headers, sid = _start(tc)
    engine = FakeEngine(SCRIPT)
    _fake_streaming(monkeypatch, engine)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        _until(ws, "turn")
        _stream_answer(ws, PATTERN)
        ws.send_json({"type": "answer_end"})
        event, before = _until(ws, "turn", "done")
        partials = [e for e in before if e["type"] == "partial"]
        assert partials, "no live captions were sent"
        assert set(partials[0]) == {"type", "stable", "tentative"}
        stables = [p["stable"] for p in partials]
        assert all(b.startswith(a) for a, b in zip(stables, stables[1:]))    # stable text only grows
        transcript = next(e for e in before if e["type"] == "transcript")
        assert transcript["text"] == " ".join(WORDS)
        assert len(engine.final_calls) >= 2                              # pieces were transcribed while talking
        ws.send_json({"type": "end"})
        _until(ws, "done")

    report = _wait_for_report(tc, headers, sid)
    first = report["turns"][0]
    assert first["answer"] == " ".join(WORDS)                           # scored from the final pass
    assert first["signals"]["fillers"].get("um") == 1                   # fillers kept in the scored text
    assert first["signals"]["wpm"] > 0                                   # word timestamps were joined


def test_captions_off_stops_partials_but_not_the_transcript(api, monkeypatch):
    from .fake_whisper import FakeEngine
    from .test_streaming import PATTERN, SCRIPT, WORDS

    tc, _ = api
    token, _, sid = _start(tc)
    engine = FakeEngine(SCRIPT)
    _fake_streaming(monkeypatch, engine)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        _until(ws, "turn")
        ws.send_json({"type": "captions", "on": False})
        _stream_answer(ws, PATTERN)
        ws.send_json({"type": "answer_end"})
        _, before = _until(ws, "turn", "done")
        assert not [e for e in before if e["type"] == "partial"]
        assert engine.partial_calls == 0
        assert {"type": "transcript", "text": " ".join(WORDS)} in before
        ws.send_json({"type": "end"})
        _until(ws, "done")


def test_silence_streamed_live_still_gets_a_retry(api, monkeypatch):
    from .fake_whisper import FakeEngine

    tc, _ = api
    token, _, sid = _start(tc)
    _fake_streaming(monkeypatch, FakeEngine([]))
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        ws.send_json({"type": "auth", "token": token})
        _until(ws, "turn")
        _stream_answer(ws, "." * 30)
        ws.send_json({"type": "answer_end"})
        event, _ = _until(ws, "retry")
        assert event["message"] == "I didn't catch that — check your mic and try again."
        ws.send_json({"type": "end"})
        _until(ws, "done")
