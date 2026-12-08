"""Coding round: coding_attempts table (additive; nothing else changes).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip what a fresh database already has.
    if "coding_attempts" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "coding_attempts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("problem_id", sa.String(80), nullable=False),
        sa.Column("language", sa.String(20), nullable=False),
        sa.Column("code", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("sandbox", sa.String(20), nullable=True),
        sa.Column("run_status", sa.String(20), nullable=True),
        sa.Column("tests_passed", sa.Integer(), nullable=True),
        sa.Column("tests_total", sa.Integer(), nullable=True),
        sa.Column("results", sa.JSON(), nullable=True),
        sa.Column("review", sa.JSON(), nullable=True),
        sa.Column("scores", sa.JSON(), nullable=True),
        sa.Column("review_prompt_version", sa.String(50), nullable=True),
        sa.Column("review_model", sa.String(120), nullable=True),
        sa.Column("elapsed_s", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_coding_attempts_user_id", "coding_attempts", ["user_id"])


def downgrade() -> None:
    if "coding_attempts" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_index("ix_coding_attempts_user_id", table_name="coding_attempts")
        op.drop_table("coding_attempts")
