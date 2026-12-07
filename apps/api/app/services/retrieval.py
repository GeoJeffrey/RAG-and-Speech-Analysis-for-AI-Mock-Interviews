"""Retrieve resume / JD passages for a question.

Postgres: pgvector cosine distance and full-text rank, fused with RRF.
Other databases (SQLite dev runs): the document's chunks are loaded and
searched with the in-memory hybrid index. Either way, a failed embedding
call degrades to keyword-only search instead of failing the request.
"""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.llm import LLMError
from core.rag import HybridIndex, rrf_fuse

from ..models import Chunk
from ..settings import get_settings
from .llm import get_llm

log = logging.getLogger(__name__)


async def _query_vector(query: str) -> list[float] | None:
    try:
        return (await get_llm().embed([query]))[0]
    except LLMError as exc:
        log.info("query embedding unavailable, keyword search only: %s", exc)
        return None


async def retrieve(db: AsyncSession, document_ids: list[uuid.UUID], query: str, k: int = 3) -> list[Chunk]:
    ids = [d for d in document_ids if d]
    if not ids or not query.strip():
        return []
    qvec = await _query_vector(query)

    if get_settings().is_postgres:
        rankings: list[list[int]] = []
        if qvec is not None:
            rows = await db.execute(
                select(Chunk.id).where(Chunk.document_id.in_(ids), Chunk.embedding.is_not(None))
                .order_by(Chunk.embedding.cosine_distance(qvec)).limit(20)  # type: ignore[attr-defined]
            )
            rankings.append([r[0] for r in rows])
        ts_query = func.plainto_tsquery("english", query)
        ts_doc = func.to_tsvector("english", Chunk.section + " " + Chunk.text)
        rows = await db.execute(
            select(Chunk.id).where(Chunk.document_id.in_(ids), ts_doc.op("@@")(ts_query))
            .order_by(func.ts_rank(ts_doc, ts_query).desc()).limit(20)
        )
        rankings.append([r[0] for r in rows])
        top = [cid for cid, _ in rrf_fuse(rankings)[:k]]
        if not top:
            return []
        chunks = (await db.execute(select(Chunk).where(Chunk.id.in_(top)))).scalars().all()
        order = {cid: i for i, cid in enumerate(top)}
        return sorted(chunks, key=lambda c: order[c.id])

    chunks = (await db.execute(select(Chunk).where(Chunk.document_id.in_(ids)))).scalars().all()
    if not chunks:
        return []
    index: HybridIndex[int] = HybridIndex()
    has_vectors = qvec is not None and all(c.embedding for c in chunks)
    index.add([c.id for c in chunks], [f"{c.section}\n{c.text}" for c in chunks],
              vectors=[c.embedding for c in chunks] if has_vectors else None)
    hits = index.search(query, qvec if has_vectors else None, k=k)
    by_id = {c.id: c for c in chunks}
    return [by_id[h.key] for h in hits]


def as_context(chunks: list[Chunk], max_chars: int = 900) -> str:
    out, used = [], 0
    for c in chunks:
        piece = f"[{c.section}] {c.text}" if c.section else c.text
        if used + len(piece) > max_chars:
            piece = piece[: max(0, max_chars - used)]
        if piece:
            out.append(piece)
            used += len(piece)
        if used >= max_chars:
            break
    return "\n".join(out) or "none"
