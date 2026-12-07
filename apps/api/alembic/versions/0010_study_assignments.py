"""Study mode: study_assignments table and sessions.study_condition.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip what a fresh database already has.
    insp = _inspector()
    if "study_assignments" not in insp.get_table_names():
        op.create_table(
            "study_assignments",
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("condition", sa.String(200), nullable=False),
            sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_study_assignments_condition", "study_assignments", ["condition"])
    if "study_condition" not in {c["name"] for c in insp.get_columns("sessions")}:
        op.add_column("sessions", sa.Column("study_condition", sa.String(200), nullable=True))


def downgrade() -> None:
    insp = _inspector()
    if "study_condition" in {c["name"] for c in insp.get_columns("sessions")}:
        with op.batch_alter_table("sessions") as batch:
            batch.drop_column("study_condition")
    if "study_assignments" in insp.get_table_names():
        op.drop_table("study_assignments")
