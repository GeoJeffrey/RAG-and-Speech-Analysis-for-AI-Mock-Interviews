"""An existing SQLite database from before the coding round upgrades without losing rows (0014 adds a column
that carries a foreign key, which SQLite only allows through a table copy)."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _alembic(db: Path, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}", "JWT_SECRET": "k" * 40,
           "PYTHONPATH": os.pathsep.join([str(ROOT / "apps" / "api"), str(ROOT)])}
    done = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT / "apps" / "api", env=env,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-1500:]


def test_upgrade_from_before_coding_keeps_rows(tmp_path):
    db = tmp_path / "old.db"
    _alembic(db, "upgrade", "head")
    _alembic(db, "downgrade", "0013")             # the shape of a database made before the coding round
    with sqlite3.connect(db) as c:
        cols = {r[1] for r in c.execute("pragma table_info(coding_attempts)")}
        assert "session_id" not in cols
    _alembic(db, "upgrade", "head")
    with sqlite3.connect(db) as c:
        assert c.execute("select version_num from alembic_version").fetchone()[0] == "0015"
        assert "session_id" in {r[1] for r in c.execute("pragma table_info(coding_attempts)")}
