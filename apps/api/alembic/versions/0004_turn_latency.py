"""Per-turn latency: turns.transcribe_ms, first_say_ms, turn_ms.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

COLUMNS = [("turns", sa.Column(name, sa.Integer(), nullable=True))
           for name in ("transcribe_ms", "first_say_ms", "turn_ms")]


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip columns a fresh database already has.
    for table, column in COLUMNS:
        if column.name not in _existing(table):
            op.add_column(table, column)


def downgrade() -> None:
    with op.batch_alter_table("turns") as batch:
        for _, column in COLUMNS:
            if column.name in _existing("turns"):
                batch.drop_column(column.name)
