"""Log the retrieved evidence for every question (additive).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("turns")}   # 0001 builds from the models
    if "evidence" not in have:
        op.add_column("turns", sa.Column("evidence", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("turns", "evidence")
