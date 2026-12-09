"""Coding question inside the live interview: session switches and attempt timer/state (additive).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

SESSION_COLUMNS = [
    sa.Column("include_coding", sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column("coding_language", sa.String(20), nullable=False, server_default="python"),
    sa.Column("coding_stage", sa.String(20), nullable=False, server_default="none"),
    sa.Column("coding_after", sa.Integer(), nullable=True),
]
ATTEMPT_COLUMNS = [
    sa.Column("session_id", sa.Uuid(), sa.ForeignKey("sessions.id", ondelete="CASCADE", name="fk_coding_attempts_session_id"), nullable=True),
    sa.Column("time_limit_s", sa.Integer(), nullable=True),
    sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("hints_used", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("ended_reason", sa.String(20), nullable=True),
    sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("live", sa.JSON(), nullable=True),
]


def _missing(table: str, columns: list[sa.Column]) -> list[sa.Column]:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}   # 0001 builds from the models
    return [c for c in columns if c.name not in have]


def upgrade() -> None:
    # batch mode: SQLite cannot add a column that carries a foreign key; it copies the table instead.
    sessions = _missing("sessions", SESSION_COLUMNS)
    if sessions:
        with op.batch_alter_table("sessions") as batch:
            for column in sessions:
                batch.add_column(column)
    attempts = _missing("coding_attempts", ATTEMPT_COLUMNS)
    if attempts:
        with op.batch_alter_table("coding_attempts") as batch:
            for column in attempts:
                batch.add_column(column)
    if "ix_coding_attempts_session_id" not in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("coding_attempts")}:
        op.create_index("ix_coding_attempts_session_id", "coding_attempts", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_coding_attempts_session_id", table_name="coding_attempts")
    with op.batch_alter_table("coding_attempts") as batch:
        for c in ATTEMPT_COLUMNS:
            batch.drop_column(c.name)
    with op.batch_alter_table("sessions") as batch:
        for c in SESSION_COLUMNS:
            batch.drop_column(c.name)
