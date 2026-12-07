"""Initial schema: users, documents, chunks (pgvector), sessions, turns,
turn scores and signals, skill snapshots.

Revision ID: 0001
Revises:
Create Date: 2026-12-04
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    from app.db import Base
    from app import models  # noqa: F401

    # The first migration builds the schema from the models in one step;
    # later migrations are generated with `alembic revision --autogenerate`.
    Base.metadata.create_all(bind)

    if bind.dialect.name == "postgresql":
        op.execute("CREATE INDEX IF NOT EXISTS ix_chunks_embedding ON chunks "
                   "USING hnsw (embedding vector_cosine_ops)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_chunks_fts ON chunks "
                   "USING gin (to_tsvector('english', section || ' ' || text))")


def downgrade() -> None:
    from app.db import Base
    from app import models  # noqa: F401

    Base.metadata.drop_all(op.get_bind())
