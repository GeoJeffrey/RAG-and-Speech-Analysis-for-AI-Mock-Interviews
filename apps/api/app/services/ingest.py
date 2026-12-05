"""Document ingestion job: parse -> chunk -> embed -> extract skills."""
from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from core.llm import LLMError
from core.rag import chunk_markdown, find_skills

from ..models import Chunk, Document
from .llm import get_llm
from .tracing import attributed
from .storage import storage

log = logging.getLogger(__name__)


def _parse_file(path: str) -> str:
    from markitdown import MarkItDown  # heavy import, kept local

    text = MarkItDown().convert(path).text_content or ""
    return "\n".join(line.rstrip() for line in text.replace("\x00", "").splitlines()).strip()


async def ingest_document(db: AsyncSession, document_id: uuid.UUID) -> None:
    doc = await db.get(Document, document_id)
    if doc is None:
        return
    try:
        if doc.storage_key:
            doc.markdown = await asyncio.to_thread(_parse_file, str(storage.path(doc.storage_key)))
        if not doc.markdown or len(doc.markdown.strip()) < 30:
            raise ValueError("Could not read enough text from this file. Is it a scanned image?")

        chunks = chunk_markdown(doc.markdown)
        vectors: list[list[float]] | None = None
        try:
            with attributed(user_id=doc.user_id):
                vectors = await get_llm().embed([c.search_text for c in chunks])
        except LLMError as exc:
            # Retrieval falls back to keyword search; the document is still usable.
            log.warning("embedding failed for document %s: %s", doc.id, exc)

        await db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
        for i, c in enumerate(chunks):
            db.add(Chunk(document_id=doc.id, idx=c.index, section=c.section, text=c.text,
                         embedding=vectors[i] if vectors else None))

        hits = find_skills(doc.markdown, detect_optional=(doc.kind == "jd"))
        doc.skills = [{"id": h.skill.id, "weight": h.weight, "evidence": h.evidence[:2]} for h in hits]
        doc.status, doc.error = "ready", None
    except Exception as exc:  # report the failure on the document instead of crashing the worker
        log.exception("ingest failed for %s", document_id)
        doc.status, doc.error = "failed", str(exc)[:500]
    await db.commit()
