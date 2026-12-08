"""Voice emotion estimate: turn_emotions table (additive; nothing else changes).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip what a fresh database already has.
    if "turn_emotions" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "turn_emotions",
        sa.Column("turn_id", sa.Integer(), sa.ForeignKey("turns.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("label", sa.String(20), nullable=False),
        sa.Column("indicator", sa.String(20), nullable=False),
        sa.Column("probs", sa.JSON(), nullable=True),
        sa.Column("indicator_probs", sa.JSON(), nullable=True),
        sa.Column("analysed_s", sa.Float(), nullable=True),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    if "turn_emotions" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("turn_emotions")
