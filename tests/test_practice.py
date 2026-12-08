"""The practice plan's schedule (apps/api/app/services/practice.py): pure functions."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.services import practice as pr  # noqa: E402

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)


def test_weak_skills_need_an_observation_and_a_low_estimate():
    state = {"sql": {"mastery": 0.31, "observations": 2}, "python": {"mastery": 0.8, "observations": 1},
             "dsa": {"mastery": 0.45, "observations": 0},       # never asked: the prior, not a finding
             "git": {"mastery": 0.49, "observations": 1}}
    assert pr.weak_skills(state) == [("sql", 0.31), ("git", 0.49)]
    assert pr.weak_skills(None) == []


def test_passing_every_review_walks_1_3_7_14_days_then_completes():
    stage, due = 0, None
    gaps = []
    for _ in range(4):
        stage, due = pr.review_outcome(stage, 0.7, NOW)
        gaps.append(None if due is None else (due - NOW).days)
    assert gaps == [3, 7, 14, None]          # after passing the 1-, 3-, 7- and 14-day reviews
    assert stage == 4


def test_a_failed_review_starts_again_at_one_day():
    assert pr.review_outcome(2, 0.55, NOW) == (0, NOW + timedelta(days=1))
    assert pr.review_outcome(0, pr.PASS_AT, NOW)[0] == 1          # exactly the pass mark passes


def test_naive_datetimes_from_sqlite_are_utc():
    assert pr.aware(datetime(2026, 12, 8, 10, 0)) == NOW
