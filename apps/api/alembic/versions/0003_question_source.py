"""Question source: sessions.question_source ("generated" | "bank") and, per
turn, question_source, grounding, grounding_source and qgen_prompt_version.

Sessions that exist before this migration asked hand-written questions, so
they are marked "bank" (new sessions default to "generated"). Their turns
are "bank", except main questions with no bank id, which the old code wrote
itself when the bank ran out: those are "fallback".

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

COLUMNS = [
    ("sessions", sa.Column("question_source", sa.String(length=20), server_default="generated", nullable=False)),
    ("turns", sa.Column("question_source", sa.String(length=20), server_default="bank", nullable=False)),
    ("turns", sa.Column("grounding", sa.Text(), nullable=True)),
    ("turns", sa.Column("grounding_source", sa.String(length=10), nullable=True)),
    ("turns", sa.Column("qgen_prompt_version", sa.String(length=50), nullable=True)),
]


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models, so on a fresh database
    # these columns already exist; only add them to databases created earlier.
    added = set()
    for table, column in COLUMNS:
        if column.name not in _existing(table):
            op.add_column(table, column)
            added.add((table, column.name))
    if ("sessions", "question_source") in added:
        op.execute("UPDATE sessions SET question_source = 'bank'")
    if ("turns", "question_source") in added:
        op.execute("UPDATE turns SET question_source = 'fallback' "
                    "WHERE bank_question_id IS NULL AND is_followup = false")


def downgrade() -> None:
    for table in ("turns", "sessions"):
        with op.batch_alter_table(table) as batch:
            for t, column in COLUMNS:
                if t == table and column.name in _existing(table):
                    batch.drop_column(column.name)
