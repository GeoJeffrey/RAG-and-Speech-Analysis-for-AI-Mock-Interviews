from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..jobs import enqueue
from ..models import Document, User
from ..schemas import DocumentOut, PasteDocumentIn
from ..security import current_user
from ..services.storage import storage
from ..settings import get_settings

router = APIRouter(prefix="/documents", tags=["documents"])
ALLOWED = {".pdf", ".docx", ".txt", ".md"}


def _out(d: Document) -> DocumentOut:
    preview = (d.markdown or "")[:400] or None
    return DocumentOut(id=d.id, kind=d.kind, filename=d.filename, status=d.status, error=d.error,
                       skills=d.skills, created_at=d.created_at, preview=preview)


async def owned_document(db: AsyncSession, user: User, document_id: uuid.UUID) -> Document:
    doc = await db.get(Document, document_id)
    if doc is None or doc.user_id != user.id:
        # 404 rather than 403, so ids of other users' documents are not confirmed.
        raise HTTPException(404, "Document not found.")
    return doc


@router.post("", response_model=DocumentOut, status_code=201)
async def upload(background: BackgroundTasks, kind: str = Form(..., pattern="^(resume|jd)$"),
                 file: UploadFile = File(...), user: User = Depends(current_user),
                 db: AsyncSession = Depends(get_db)) -> DocumentOut:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(400, f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED))}")
    data = await file.read()
    if len(data) > get_settings().max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File too large (max {get_settings().max_upload_mb} MB).")
    key = storage.save(data, suffix, prefix=f"{user.id}/documents")
    doc = Document(user_id=user.id, kind=kind, filename=(file.filename or "upload")[:255], storage_key=key)
    db.add(doc)
    await db.commit()
    await enqueue("ingest_document", doc.id, background=background)
    return _out(doc)


@router.post("/text", response_model=DocumentOut, status_code=201)
async def paste_text(body: PasteDocumentIn, background: BackgroundTasks, user: User = Depends(current_user),
                     db: AsyncSession = Depends(get_db)) -> DocumentOut:
    doc = Document(user_id=user.id, kind=body.kind, filename=body.title, markdown=body.text.strip())
    db.add(doc)
    await db.commit()
    await enqueue("ingest_document", doc.id, background=background)
    return _out(doc)


@router.get("", response_model=list[DocumentOut])
async def list_documents(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[DocumentOut]:
    rows = await db.execute(select(Document).where(Document.user_id == user.id).order_by(Document.created_at.desc()))
    return [_out(d) for d in rows.scalars()]


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)) -> DocumentOut:
    return _out(await owned_document(db, user, document_id))


@router.get("/{document_id}/file")
async def download(document_id: uuid.UUID, user: User = Depends(current_user),
                   db: AsyncSession = Depends(get_db)) -> FileResponse:
    doc = await owned_document(db, user, document_id)
    if not doc.storage_key:
        raise HTTPException(404, "This document was pasted as text and has no file.")
    return FileResponse(storage.path(doc.storage_key), filename=doc.filename,
                        headers={"Cache-Control": "private, no-store"})


@router.delete("/{document_id}", status_code=204)
async def delete_document(document_id: uuid.UUID, user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)) -> Response:
    doc = await owned_document(db, user, document_id)
    if doc.storage_key:
        storage.delete(doc.storage_key)
    await db.delete(doc)
    await db.commit()
    return Response(status_code=204)
