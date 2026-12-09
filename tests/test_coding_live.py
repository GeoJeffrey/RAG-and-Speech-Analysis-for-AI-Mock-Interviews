"""The coding question inside a live interview (apps/api/app/routers/live.py, services/coding_live.py), against the
fake model and the subprocess sandbox. Skipped when the API dependencies are not installed."""
import time

import pytest

from .fakes import CODING_SAY
from .test_live import ANSWER, _start, _until, _wait_for_report, api  # noqa: F401  (api is a fixture)

LIMIT_S = 3


@pytest.fixture(autouse=True)
def coding_env(monkeypatch):
    monkeypatch.setenv("CODING_TIME_LIMIT_S", str(LIMIT_S))
    monkeypatch.setenv("CODING_SANDBOX", "subprocess")
    monkeypatch.setenv("CODING_ROUND", "1")
    monkeypatch.setenv("STUDY_MODE", "0")


def _to_coding(ws, token):
    ws.send_json({"type": "auth", "token": token})
    _until(ws, "turn")
    ws.send_json({"type": "text_answer", "text": ANSWER})
    _until(ws, "turn")                       # question 2
    ws.send_json({"type": "text_answer", "text": ANSWER})
    return _until(ws, "coding_open")


def _said(events):
    return "".join(e["text"] for e in events if e["type"] == "say_delta")


def test_technical_interview_codes_times_out_then_asks_the_next_question(api):
    tc, _ = api
    token, headers, sid = _start(tc, round_type="technical", include_coding=True, max_questions=4)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        opened, before = _to_coding(ws, token)
        said = _said(before)
        assert "Let's do a short coding problem. You have 3 seconds." in said
        assert "I'll put it on the screen" in said
        snap = opened["coding"]
        assert snap["problem"]["title"] and snap["problem"]["examples"] and snap["code"]
        assert snap["limit_s"] == LIMIT_S and snap["sandbox"] in ("docker", "subprocess")

        ws.send_json({"type": "coding_clarify", "text": "Can the list be empty?"})
        _, said_events = _until(ws, "say_done")
        assert CODING_SAY in _said(said_events)

        ws.send_json({"type": "coding_hint"})
        state, _ = _until(ws, "coding_state")
        while state.get("stage") != "open":
            state, _ = _until(ws, "coding_state")
        assert state["hints_used"] == 1

        # Nobody pressed "I'm done": the server's clock ends the problem and submits what is there.
        followup, events = _until(ws, "coding_followup")
        said = _said(events)
        assert "Time's up, let's look at what you have." in said
        assert "tests pass" in said or "Tests" in said or "tests" in said
        result = next(e for e in events if e["type"] == "coding_result")["result"]
        assert result["total"] > result["passed"] >= 0 and result["cases"]
        assert followup["question"].endswith("?")

        ws.send_json({"type": "text_answer", "text": "I would stream the input in chunks."})
        nxt, after = _until(ws, "turn")
        assert any(e["type"] == "coding_closed" for e in after)
        assert _said(after).startswith("Thanks. Let's move on.")
        assert _said(after).endswith(nxt["turn"]["question_text"])
        assert nxt["progress"]["asked"] == 3

        ws.send_json({"type": "end"})
        _until(ws, "done")

    report = _wait_for_report(tc, headers, sid)
    coding = report["coding"]
    assert coding["problem"]["title"] and coding["tests_total"] and coding["hints_used"] == 1
    assert coding["ended_reason"] == "time_up" and coding["time_limit_s"] == LIMIT_S
    assert coding["code"] and coding["review"]["time_complexity"]
    # not mixed into the answer scores
    assert all(t["question_type"] != "coding" for t in report["turns"])


def test_refresh_keeps_the_code_and_the_clock(api):
    tc, _ = api
    token, headers, sid = _start(tc, round_type="technical", include_coding=True, max_questions=4)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        opened, _ = _to_coding(ws, token)
        ws.send_json({"type": "coding_code", "code": "def solve(*a):\n    return 42\n", "language": "python"})
        time.sleep(0.3)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:        # page reload
        ws.send_json({"type": "auth", "token": token})
        again, _ = _until(ws, "coding_open")
        assert again["coding"]["code"] == "def solve(*a):\n    return 42\n"
        assert again["coding"]["deadline_ms"] == opened["coding"]["deadline_ms"]
        assert again["coding"]["attempt_id"] == opened["coding"]["attempt_id"]


def test_done_early_submits_and_never_runs_in_the_api_process(api):
    tc, _ = api
    token, headers, sid = _start(tc, round_type="technical", include_coding=True, max_questions=4)
    with tc.websocket_connect(f"/sessions/{sid}/live") as ws:
        _to_coding(ws, token)
        ws.send_json({"type": "coding_done", "code": "import os\nos._exit(3)\n", "language": "python"})   # would kill us
        _, events = _until(ws, "coding_followup")
        assert "Thanks, let's look at what you have." in _said(events)
        ws.send_json({"type": "text_answer", "text": "Chunks."})
        _until(ws, "turn")                                           # the server is still alive


def test_study_mode_and_other_rounds_never_show_coding(api, monkeypatch):
    tc, _ = api
    token, headers, sid = _start(tc, round_type="hr", include_coding=True, max_questions=3)
    s = tc.get(f"/sessions/{sid}", headers=headers).json()
    assert s["coding"] == {"stage": "none", "include": False}
    token, headers, sid = _start(tc, email="off@example.com", round_type="technical", max_questions=3)
    assert tc.get(f"/sessions/{sid}", headers=headers).json()["coding"]["stage"] == "none"
    from app.services import coding_live
    monkeypatch.setenv("STUDY_MODE", "1")
    from app.settings import get_settings
    get_settings.cache_clear()
    try:
        assert coding_live.enabled_for("technical", True) is False
    finally:
        monkeypatch.setenv("STUDY_MODE", "0")
        get_settings.cache_clear()


def test_plain_english_return_is_not_mistaken_for_code():
    from core.coding.live import leaks_solution
    assert leaks_solution("The input is a list of integers and you return one number.") is None
    assert leaks_solution("You return the index of the first match, or -1.") is None
    assert leaks_solution("    return a + b;") == "it contains code"
    assert leaks_solution("x = 1\n    return total") == "it contains code"
