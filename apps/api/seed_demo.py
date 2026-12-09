"""Create the public demo account with four finished example interviews and their reports.

    python apps/api/seed_demo.py            # create it if it is missing (safe to run on every start)
    python apps/api/seed_demo.py --reset    # delete and recreate it (undo visitors' changes)

The account is DEMO_EMAIL / DEMO_PASSWORD (settings; defaults demo@example.com and
demo-interview). The interviews come from data/demo/example_interview.yaml: a fictional
candidate, written by hand, with three earlier interviews so the dashboard shows a trend.
Documents, turns, rubric scores, speech signals and skill history are written directly, the
way the scoring job writes them, so no model is called for them; each report is then built by
the app's own build_report (averages, speech summary, skills, practice plan) and its written
summary is replaced by the one in the file, so the demo looks the same on every host. Filler
and hedge counts come from the app's own detector run on each answer, so they always match
the transcript. Set DEMO_EMAIL in the API's environment as well: the API then refuses to
delete the shared demo account.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the shared core package

FIXTURE = Path(__file__).resolve().parents[2] / "data" / "demo" / "example_interview.yaml"


def load_fixture(path: Path = FIXTURE) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


async def seed(reset: bool = False, fixture: dict[str, Any] | None = None) -> str:
    """Create the demo account and its interviews; returns what was done."""
    from sqlalchemy import delete, select

    from app.db import SessionLocal
    from app.models import Chunk, Document, User
    from app.security import hash_password
    from app.settings import get_settings
    from core.rag import chunk_markdown
    from core.rag.skills import find_skills

    data = fixture or load_fixture()
    settings = get_settings()
    email = (settings.demo_email or "demo@example.com").lower()
    now = datetime.now(timezone.utc)
    # Oldest first, so the dashboard's trend and skill history build up in order; the main interview last.
    sessions = [*data.get("history", []), {k: data[k] for k in ("role_title", "round_type", "turns", "report")}
                | {"days_ago": data.get("days_ago", 1)}]
    first_day = max(s.get("days_ago", 1) for s in sessions)
    async with SessionLocal() as db:
        existing = await db.scalar(select(User).where(User.email == email))
        if existing is not None and not reset:
            return f"demo account {email} already exists (use --reset to recreate it)"
        if existing is not None:
            await db.execute(delete(User).where(User.id == existing.id))   # cascades to everything of theirs
            await db.commit()

        u = data["user"]
        user = User(email=email, password_hash=hash_password(settings.demo_password), name=u["name"],
                    target_role=u.get("target_role", ""), level=u.get("level", "fresher"), consented_at=now)
        db.add(user)
        await db.flush()

        docs = {}
        for kind in ("resume", "jd"):
            text = data[kind].strip()
            hits = find_skills(text, detect_optional=(kind == "jd"))
            doc = Document(user_id=user.id, kind=kind, filename=f"demo-{kind}.md", storage_key=None, status="ready",
                           markdown=text, created_at=now - timedelta(days=first_day, hours=1),
                           skills=[{"id": h.skill.id, "weight": h.weight, "evidence": h.evidence[:2]} for h in hits])
            db.add(doc)
            await db.flush()
            # No embeddings: retrieval falls back to keyword search, as with any failed embedding.
            for c in chunk_markdown(text):
                db.add(Chunk(document_id=doc.id, idx=c.index, section=c.section, text=c.text, embedding=None))
            docs[kind] = {"id": doc.id, "text": text}
        await db.commit()
        user_id = user.id

    overall = None
    for entry in sessions:
        overall = await _add_session(user_id, docs, entry, now - timedelta(days=entry.get("days_ago", 1), hours=2))
    async with SessionLocal() as db:
        from app.models import PracticeItem
        for skill, plan in (data.get("practice") or {}).items():   # where the practice plan stands
            item = await db.scalar(select(PracticeItem).where(PracticeItem.user_id == user_id, PracticeItem.skill == skill))
            if item is not None:
                item.stage, item.reviews = plan["stage"], plan["reviews"]
                item.due_at = now + timedelta(days=plan["due_in_days"])
        await db.commit()
    return (f"created demo account {email} with {len(sessions)} finished interviews "
            f"(latest overall {overall}) for user {user_id}")


async def _add_session(user_id, docs, entry: dict[str, Any], started: datetime) -> float | None:
    """One finished interview, written the way the scoring job writes it, then the app's own report."""
    from app.db import SessionLocal
    from app.models import InterviewSession, SkillSnapshot, Turn, TurnScore, TurnSignals
    from app.services import interview
    from core.llm.prompts import JUDGE_VERSION
    from core.scoring.judge import evidence_in_answer, overall_from_criteria
    from core.scoring.rubrics import rubric_for
    from core.speech.fillers import detect_fillers

    async with SessionLocal() as db:
        model, gap = interview._skill_model_for(docs["resume"]["text"], docs["jd"]["text"])
        session = InterviewSession(
            user_id=user_id, resume_id=docs["resume"]["id"], jd_id=docs["jd"]["id"], role_title=entry["role_title"],
            round_type=entry.get("round_type", "technical"),
            max_questions=len([t for t in entry["turns"] if not t.get("followup")]),
            policy="adaptive", retrieval_mode="hybrid", judge_mode="rubric", question_source="generated",
            status="scoring", skill_gap=gap, skill_state=model.snapshot(), started_at=started,
            models_used={"judge": {"active": "groq/openai/gpt-oss-120b"}, "chat": {"active": "groq/openai/gpt-oss-20b"}},
        )
        db.add(session)
        await db.flush()

        at = started
        for seq, t in enumerate(entry["turns"], start=1):
            rubric = rubric_for(t["question_type"])
            scores = {name: float(v[0]) for name, v in t["scores"].items()}
            overall = overall_from_criteria(rubric, scores)
            asked, at = at, at + timedelta(minutes=2)
            turn = Turn(session_id=session.id, seq=seq, skill=t["skill"], question_type=t["question_type"],
                        difficulty=t.get("difficulty", 2), is_followup=bool(t.get("followup")),
                        question_text=t["question"].strip(), question_source=t.get("source", "generated"),
                        grounding=t.get("grounding"), grounding_source=t.get("grounding_source"),
                        answer_text=t["answer"].strip(), asked_at=asked, answered_at=at, score_status="ok",
                        overall=overall, confidence=0.9, feedback=t.get("feedback"),
                        model_answer_hint=t.get("model_answer_hint"),
                        turn_ms=t.get("latency", {}).get("turn_ms"), first_say_ms=t.get("latency", {}).get("first_say_ms"),
                        policy_reason="demo")
            db.add(turn)
            await db.flush()
            for name, (score, evidence, reason) in t["scores"].items():
                db.add(TurnScore(turn_id=turn.id, criterion=name, score=float(score), std=0.0, evidence=evidence,
                                 evidence_verified=evidence_in_answer(evidence, turn.answer_text), reason=reason,
                                 samples=1, model="groq/openai/gpt-oss-120b", prompt_version=JUDGE_VERSION,
                                 rubric_version=rubric.version or "", judge_mode="rubric", retrieval_mode="hybrid"))
            sig = t.get("signals") or {}
            spoken = detect_fillers(turn.answer_text)   # fillers and hedges counted in the transcript itself
            db.add(TurnSignals(turn_id=turn.id, words=spoken.total_words, wpm=sig.get("wpm"),
                               pause_count=sig.get("pause_count"), long_pause_count=sig.get("long_pause_count"),
                               mean_pause_s=sig.get("mean_pause_s"), pitch_variation_st=sig.get("pitch_variation_st"),
                               filler_count=spoken.total_fillers, filler_rate_pct=spoken.filler_rate_pct,
                               fillers=spoken.found, hedges=spoken.hedges, eye_contact_pct=sig.get("eye_contact_pct"),
                               posture_score=sig.get("posture_score"), fidget_index=sig.get("fidget_index"), spoken=True))
            est = model.update(turn.skill, overall / 100.0, 0.9)
            db.add(SkillSnapshot(user_id=user_id, session_id=session.id, skill=turn.skill, mastery=est.mastery,
                                 variance=est.variance, created_at=at))
        session.skill_state = model.snapshot()
        session.ended_at = at
        await db.commit()
        session_id = session.id

    # The app's own report: averages, speech summary, skills and the practice plan. Its written
    # summary needs a model; the demo's is replaced by the fixed one either way.
    async with SessionLocal() as db:
        await interview.build_report(db, session_id)
    async with SessionLocal() as db:
        from sqlalchemy import delete

        from app.models import ModelCall
        # The seed calls no model. The one attempt at the report's summary (replaced just below, and
        # failing without a model server) must not show up as usage on the report.
        await db.execute(delete(ModelCall).where(ModelCall.session_id == session_id))
        session = await db.get(InterviewSession, session_id)
        session.report = {**(session.report or {}), **entry["report"]}
        await db.commit()
        return session.overall_score


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="delete the demo account and create it again")
    args = ap.parse_args(argv)

    async def run() -> str:
        import app.models  # noqa: F401  (registers every table on Base before create_all)
        from app.db import Base, engine
        from app.settings import get_settings

        try:
            if not get_settings().is_postgres:   # SQLite: the API creates tables on start; do the same here
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
            return await seed(reset=args.reset)
        finally:
            await engine.dispose()

    print(asyncio.run(run()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
