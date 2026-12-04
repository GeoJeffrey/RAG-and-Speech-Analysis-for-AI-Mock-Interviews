"""Experiment switches: retrieval_mode and judge_mode on sessions, recorded on
every turn score. Server defaults ("hybrid", "rubric") keep existing rows valid.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

COLUMNS = [
    ("sessions", "retrieval_mode", "hybrid"),
    ("sessions", "judge_mode", "rubric"),
    ("turn_scores", "judge_mode", "rubric"),
    ("turn_scores", "retrieval_mode", "hybrid"),
]


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models, so on a fresh database
    # these columns already exist; only add them to databases created earlier.
    for table, column, default in COLUMNS:
        if column not in _existing(table):
            op.add_column(table, sa.Column(column, sa.String(length=20), server_default=default, nullable=False))


def downgrade() -> None:
    for table in ("turn_scores", "sessions"):
        with op.batch_alter_table(table) as batch:
            for t, column, _ in COLUMNS:
                if t == table and column in _existing(table):
                    batch.drop_column(column)
