"""Voice emotion estimate (VOICE_EMOTION=1): the model wrapper with a fake ONNX
session (CI never downloads models), the background job and API, and the
agreement script."""
import asyncio
import csv
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.speech import emotion as em  # noqa: E402
from eval import emotion_check as ec  # noqa: E402

LABELS = ["angry", "calm", "disgust", "fearful", "happy", "neutral", "sad", "surprised"]


class FakeSession:
    """Stands in for onnxruntime.InferenceSession: a fixed logit vector, and a record of input lengths."""

    def __init__(self, favourite: str):
        self.logits = np.full(8, -2.0)
        self.logits[LABELS.index(favourite)] = 3.0
        self.lengths = []

    def get_inputs(self):
        return [type("I", (), {"name": "input_values"})()]

    def run(self, _outputs, feeds):
        x = feeds["input_values"]
        assert x.dtype == np.float32 and x.shape[0] == 1
        assert abs(float(x.mean())) < 1e-3 and abs(float(x.std()) - 1) < 1e-2   # normalised like the extractor
        self.lengths.append(x.shape[1])
        return [self.logits[None, :]]


def model(favourite="fearful"):
    return em.EmotionModel(FakeSession(favourite), LABELS)


def tone(seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * em.SAMPLE_RATE)) / em.SAMPLE_RATE
    return (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_estimate_dominant_label_and_indicator():
    est = model("fearful").estimate(tone(5))
    assert est.label == "fearful" and est.indicator == "nervous"
    assert abs(sum(est.probs.values()) - 1) < 1e-3 and abs(sum(est.indicator_probs.values()) - 1) < 1e-3
    assert model("calm").estimate(tone(5)).indicator == "calm"
    assert model("happy").estimate(tone(5)).indicator == "confident"


def test_long_answers_are_capped_at_three_windows():
    m = model()
    est = m.estimate(tone(95))
    assert m.session.lengths == [int(em.WINDOW_S * em.SAMPLE_RATE)] * 3
    assert est.analysed_s == em.MAX_ANALYSED_S
    assert len(em.windows(tone(25))) == 3 and len(em.windows(tone(4))) == 1


def test_too_short_audio_gives_no_estimate():
    assert model().estimate(tone(0.5)) is None


def test_indicator_groups_cover_known_labels_only():
    grouped = {c for cls in em.INDICATOR_GROUPS.values() for c in cls}
    assert grouped <= set(em.NAMES.values())
    assert set(em.NAMES.values()) - grouped == {"disgust"}


def test_model_downloads_over_plain_https_once(tmp_path, monkeypatch):
    fetched = []
    monkeypatch.setattr(em, "_download", lambda url, dest: (fetched.append(url), dest.parent.mkdir(parents=True, exist_ok=True),
                                                             dest.write_text("{}")))
    em.ensure_model(tmp_path)
    em.ensure_model(tmp_path)
    assert len(fetched) == 2 and all(u.startswith("https://huggingface.co/onnx-community/") for u in fetched)


# ── agreement script ────────────────────────────────────────────────────────
def test_kappa_and_agreement():
    assert ec.cohen_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1.0
    assert abs(ec.cohen_kappa(["a", "a", "b", "b"], ["a", "b", "a", "b"])) < 1e-9
    a = ec.agreement(["calm", "calm", "nervous"], ["calm", "nervous", "nervous"])
    assert a["n"] == 3 and abs(a["accuracy"] - 2 / 3) < 1e-9 and a["confusion"][0] == [1, 1, 0]


def test_emotion_check_reads_a_ratings_csv(tmp_path):
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"x")
    rows = [{"audio": str(audio), "rater_indicator": "nervous", "rater_emotion": "fearful"},
            {"audio": str(audio), "rater_indicator": "calm"},
            {"audio": str(tmp_path / "missing.wav"), "rater_indicator": "calm"}]
    fixed = em.summarise({k: (0.9 if k == "fearful" else 0.1 / 7) for k in LABELS}, 5)
    ind, emo, skipped = ec.run(rows, lambda path: fixed)
    assert skipped == 1 and ind["n"] == 2 and ind["accuracy"] == 0.5
    assert emo["n"] == 1 and emo["accuracy"] == 1.0
    text = ec.report(ind, emo, skipped)
    assert "Cohen's kappa" in text and "never as a score" in text


# ── job and API ─────────────────────────────────────────────────────────────
@pytest.fixture
def app_client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiosqlite")
    httpx = pytest.importorskip("httpx")

    def make(enabled: bool):
        os.environ.update(DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path}/e-{enabled}.db",
                          STORAGE_DIR=str(tmp_path / "storage"), JWT_SECRET="test-secret-" + "x" * 40,
                          VOICE_EMOTION="1" if enabled else "0")
        os.environ.pop("REDIS_URL", None)
        api_dir = str(ROOT / "apps" / "api")
        if api_dir not in sys.path:
            sys.path.insert(0, api_dir)
        for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
            del sys.modules[mod]
        from app.db import Base, engine
        from app.main import app

        async def setup():
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

        asyncio.run(setup())
        return app, lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    yield make
    os.environ.pop("VOICE_EMOTION", None)


async def _user_with_spoken_turn(c):
    from app import models
    from app.db import SessionLocal
    from app.services.storage import storage

    r = await c.post("/auth/register", json={"email": "v@example.com", "password": "password123", "consent": True})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = (await c.get("/me", headers=h)).json()
    async with SessionLocal() as db:
        s = models.InterviewSession(user_id=__import__("uuid").UUID(me["id"]), status="completed")
        db.add(s)
        await db.flush()
        key = storage.save(b"fake audio", ".webm", prefix=f"{me['id']}/audio/{s.id}")
        t = models.Turn(session_id=s.id, seq=1, skill="python", question_type="technical", question_text="Q?",
                        answer_text="An answer.", audio_key=key)
        db.add(t)
        await db.commit()
        return h, s.id, t.id


def test_job_stores_estimate_and_api_shows_it_as_experimental(app_client, monkeypatch):
    _, make = app_client(True)

    async def flow():
        async with make() as c:
            h, sid, tid = await _user_with_spoken_turn(c)
            from app import jobs
            from app.services import emotion as svc

            fixed = em.summarise({k: (0.8 if k == "calm" else 0.2 / 7) for k in LABELS}, 12.0)
            monkeypatch.setattr(svc, "_estimate", lambda path: {**fixed.as_dict(), "model": "fake"})
            await svc.after_answer(tid)                      # in-process task without Redis
            await asyncio.sleep(0.2)
            await jobs.run_job("estimate_emotion", tid)      # a second run is a no-op
            body = (await c.get(f"/sessions/{sid}/emotion", headers=h)).json()
            assert body["turns"] == [{"seq": 1, "label": "calm", "indicator": "calm",
                                      "indicator_probs": fixed.indicator_probs, "probs": fixed.probs, "analysed_s": 12.0}]
            assert "not a score" in body["note"]

    asyncio.run(flow())


def test_switched_off_means_no_job_and_404(app_client, monkeypatch):
    _, make = app_client(False)

    async def flow():
        async with make() as c:
            h, sid, tid = await _user_with_spoken_turn(c)
            from app.services import emotion as svc

            called = []
            monkeypatch.setattr(svc, "_estimate", lambda path: called.append(path))
            await svc.after_answer(tid)
            await asyncio.sleep(0.1)
            assert called == []
            assert (await c.get(f"/sessions/{sid}/emotion", headers=h)).status_code == 404

    asyncio.run(flow())


def test_estimate_is_not_read_by_scoring_or_reports():
    """The research freeze: nothing outside the emotion modules reads turn_emotions."""
    readers = []
    for path in list((ROOT / "apps" / "api" / "app").rglob("*.py")) + list((ROOT / "core").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "TurnEmotion" in text or "turn_emotions" in text or "core.speech.emotion" in text:
            readers.append(path.relative_to(ROOT).as_posix())
    assert sorted(readers) == ["apps/api/app/models.py", "apps/api/app/routers/emotion.py",
                               "apps/api/app/services/emotion.py"]
