"""Re-embed every stored chunk with the current embedding model.

    python apps/api/reindex_embeddings.py            # after changing LLM_EMBED_MODEL
    python apps/api/reindex_embeddings.py --dry-run

Vectors from different embedding models cannot be compared, so after switching
the embed role (for example to ollama/interview-embed) every stored chunk must be
embedded again. The new model must have the dimensions the database expects
(config: roles.embed.dimensions; Postgres: the vector column, app/models.py
EMBED_DIM); the script checks this on the first batch and stops if they differ.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the shared core package


async def reindex(batch: int, dry_run: bool) -> int:
    from sqlalchemy import select

    from app.db import SessionLocal, engine
    from app.models import Chunk
    from app.services.llm import get_llm

    llm = get_llm()
    expected = llm.config.role("embed").dimensions
    done = 0
    try:
        async with SessionLocal() as db:
            chunks = (await db.execute(select(Chunk).order_by(Chunk.id))).scalars().all()
            print(f"{len(chunks)} chunks to re-embed with {llm.config.role('embed').primary}")
            for i in range(0, len(chunks), batch):
                part = chunks[i:i + batch]
                # The same text ingest embeds (core.rag.Chunk.search_text): section heading, then text.
                vectors = await llm.embed([f"{c.section}\n{c.text}" if c.section else c.text for c in part])
                if expected and vectors and len(vectors[0]) != expected:
                    raise SystemExit(f"model returns {len(vectors[0])} dimensions, config expects {expected}")
                if not dry_run:
                    for c, v in zip(part, vectors):
                        c.embedding = v
                    await db.commit()
                done += len(part)
    finally:
        await engine.dispose()
    print(f"{'checked' if dry_run else 're-embedded'} {done} chunks")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return asyncio.run(reindex(args.batch, args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
