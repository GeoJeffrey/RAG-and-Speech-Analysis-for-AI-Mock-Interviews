"""Panel round: turns.persona (who asked; data/personas.yaml).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-05
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _existing(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 0001 builds the schema from the current models: skip if a fresh database already has it.
    if "persona" not in _existing("turns"):
        op.add_column("turns", sa.Column("persona", sa.String(length=30), nullable=True))


def downgrade() -> None:
    if "persona" in _existing("turns"):
        with op.batch_alter_table("turns") as batch:
            batch.drop_column("persona")
