"""Barge-in: turns.interrupted (the candidate talked over the question).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip if a fresh database already has it.
    if "interrupted" not in _existing("turns"):
        op.add_column("turns", sa.Column("interrupted", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    if "interrupted" in _existing("turns"):
        with op.batch_alter_table("turns") as batch:
            batch.drop_column("interrupted")
