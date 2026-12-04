"""Audio retention: recordings older than AUDIO_RETENTION_DAYS are deleted
from storage and unlinked from their turn; recent ones are kept. Skipped
when the API dependencies are not installed."""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("aiosqlite")

from sqlalchemy import select  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))


@pytest.fixture
def api(tmp_path):
    """Fresh app modules on a temp SQLite database and a temp storage dir."""
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ["AUDIO_RETENTION_DAYS"] = "30"
    os.environ.pop("REDIS_URL", None)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]

    from app import jobs, models
    from app.db import Base, SessionLocal, engine
    from app.services import retention
    from app.services.storage import storage

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    yield {"models": models, "SessionLocal": SessionLocal, "retention": retention, "storage": storage,
           "jobs": jobs, "engine": engine}
    asyncio.run(engine.dispose())
    os.environ.pop("AUDIO_RETENTION_DAYS", None)


def test_old_audio_is_deleted_and_recent_audio_kept(api):
    m, storage = api["models"], api["storage"]
    now = datetime.now(timezone.utc)
    assert storage.root.is_relative_to(Path(os.environ["STORAGE_DIR"]).resolve())

    async def flow():
        async with api["SessionLocal"]() as db:
            user = m.User(email="r@example.com", password_hash="x", consented_at=now)
            db.add(user)
            await db.flush()
            session = m.InterviewSession(user_id=user.id, round_type="mixed", status="completed")
            db.add(session)
            await db.flush()
            old_key = storage.save(b"old audio", ".webm", prefix=f"{user.id}/audio/{session.id}")
            new_key = storage.save(b"new audio", ".webm", prefix=f"{user.id}/audio/{session.id}")
            turns = [
                m.Turn(session_id=session.id, seq=1, skill="sql", question_type="technical", question_text="Q1",
                       answer_text="old", audio_key=old_key, answered_at=now - timedelta(days=45)),
                m.Turn(session_id=session.id, seq=2, skill="sql", question_type="technical", question_text="Q2",
                       answer_text="new", audio_key=new_key, answered_at=now - timedelta(days=2)),
                m.Turn(session_id=session.id, seq=3, skill="sql", question_type="technical", question_text="Q3",
                       answer_text="typed", audio_key=None, answered_at=now - timedelta(days=90)),
            ]
            db.add_all(turns)
            await db.commit()
            ids = [t.id for t in turns]

        async with api["SessionLocal"]() as db:
            deleted = await api["retention"].delete_old_audio(db)
        assert deleted == 1
        assert not storage.path(old_key).exists()
        assert storage.path(new_key).read_bytes() == b"new audio"

        async with api["SessionLocal"]() as db:
            rows = {t.id: t for t in (await db.execute(select(m.Turn).where(m.Turn.id.in_(ids)))).scalars()}
        assert rows[ids[0]].audio_key is None and rows[ids[0]].answer_text == "old"   # transcript kept
        assert rows[ids[1]].audio_key == new_key

        async with api["SessionLocal"]() as db:   # nothing left to delete
            assert await api["retention"].delete_old_audio(db) == 0

    asyncio.run(flow())


def test_periodic_loop_runs_at_once_repeats_and_cancels(api, monkeypatch):
    jobs = api["jobs"]
    runs: list[int] = []

    async def fake_job(db):
        runs.append(1)
        if len(runs) == 2:
            raise RuntimeError("a failed run must not stop the loop")

    monkeypatch.setitem(jobs.JOBS, "delete_old_audio", fake_job)

    async def flow():
        task = asyncio.create_task(jobs.run_periodically("delete_old_audio", interval_s=0.01))
        for _ in range(200):
            if len(runs) >= 3:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(flow())
    assert len(runs) >= 3
