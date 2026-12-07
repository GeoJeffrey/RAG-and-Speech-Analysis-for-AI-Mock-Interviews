"""Study consent on users: study_consent_version, study_consent_at.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

COLUMNS = {"study_consent_version": sa.String(40), "study_consent_at": sa.DateTime(timezone=True)}


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip columns a fresh database already has.
    for name, type_ in COLUMNS.items():
        if name not in _existing("users"):
            op.add_column("users", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        for name in COLUMNS:
            if name in _existing("users"):
                batch.drop_column(name)
