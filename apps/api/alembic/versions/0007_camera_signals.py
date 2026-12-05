"""Camera signals from the browser: turn_signals.posture_score, fidget_index.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-05
"""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

COLUMNS = ("posture_score", "fidget_index")


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip columns a fresh database already has.
    for name in COLUMNS:
        if name not in _existing("turn_signals"):
            op.add_column("turn_signals", sa.Column(name, sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("turn_signals") as batch:
        for name in COLUMNS:
            if name in _existing("turn_signals"):
                batch.drop_column(name)
