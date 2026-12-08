"""Import into Paperless: start it and retry failed documents."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .. import jobs
from ..messages import M, message_from
from ..models import BatchStatus, build_documents
from .context import Ctx
from .schemas import ImportInput

router = APIRouter(prefix="/api")


@router.post("/batches/{batch_id}/import", status_code=202)
def start_import(ctx: Ctx, batch_id: str, payload: ImportInput) -> dict[str, Any]:
    """Builds the documents from the review and starts the import into Paperless."""
    with ctx.store.edit(batch_id) as batch:
        if batch.status != BatchStatus.REVIEW:
            raise HTTPException(409, M("import.review_only"))
        documents = build_documents(batch.pages)
        if not documents:
            raise HTTPException(422, M("import.no_documents"))
        batch.documents = documents
        batch.tag_mode = payload.tag_mode
        batch.status = BatchStatus.IMPORTING
    ctx.worker.schedule_import(batch_id)
    return ctx.summary(ctx.store.load(batch_id))


@router.post("/batches/{batch_id}/documents/{no}/retry", status_code=202)
def retry(ctx: Ctx, batch_id: str, no: int) -> dict[str, Any]:
    """Imports one failed document again."""
    ctx.load_in_status(batch_id, BatchStatus.IMPORTING)
    try:
        jobs.retry_document(ctx.store, batch_id, no)
    except ValueError as error:
        raise HTTPException(409, message_from(error)) from error
    ctx.worker.schedule_import(batch_id)
    return ctx.summary(ctx.store.load(batch_id))
