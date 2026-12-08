"""Batches: list, upload, fetch, rename, delete, page images."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..imaging import pdf_ops
from ..messages import M, current_language, message_from, with_filenames
from ..models import NAME_MAX, BatchStatus
from ..store import IMAGE_KINDS, BatchBusy
from .context import Ctx, content_of
from .schemas import NameInput

router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness check for the container health check."""
    return {"status": "ok"}


@router.get("/batches")
def listing(ctx: Ctx) -> list[dict[str, Any]]:
    """All batches with their key figures, newest first."""
    return [ctx.summary(s) for s in ctx.store.all()]


@router.post("/batches", status_code=201)
def upload_pdf(
    ctx: Ctx,
    name: str = Form(..., max_length=NAME_MAX),
    mode: str = Form(...),
    back_reversed: bool = Form(True),
    front: UploadFile | None = File(None),
    back: UploadFile | None = File(None),
    files: list[UploadFile] = File(default_factory=list),
) -> dict[str, Any]:
    """Creates a batch from uploaded PDFs: front and back side for "two_pass", one or more files for "single"."""
    name = " ".join(name.split())
    if not name:
        raise HTTPException(422, M("batch.name_missing"))
    if mode == "two_pass":
        if front is None or back is None:
            raise HTTPException(422, M("upload.two_files"))
        uploads = [front, back]
    elif mode == "single":
        uploads = sorted(files, key=lambda d: d.filename or "")
        if not uploads:
            raise HTTPException(422, M("upload.one_file"))
    else:
        raise HTTPException(422, M("upload.mode"))

    store, settings = ctx.store, ctx.settings
    staging = store.tmp_dir / uuid.uuid4().hex
    staging.mkdir()
    try:
        paths: list[Path] = []
        for i, upload in enumerate(uploads):
            dest = staging / f"{i:03d}.pdf"
            with open(dest, "wb") as f:
                shutil.copyfileobj(upload.file, f)
            paths.append(dest)
        try:
            figures = [pdf_ops.page_count(p) for p in paths]
            if mode == "two_pass" and figures[0] != figures[1]:
                raise pdf_ops.PageCountError(figures[0], figures[1])
        except pdf_ops.PdfInputError as error:
            # The user sees the file name, not the internal name
            names = {p.name: u.filename or p.name for p, u in zip(paths, uploads, strict=True)}
            raise HTTPException(422, with_filenames(message_from(error), names)) from error
        if sum(figures) > settings.max_pages:
            raise HTTPException(422, M("upload.too_many_pages", pages=sum(figures), max=settings.max_pages))
        batch = store.create_from_files(name, mode, back_reversed, staging, figures, language=current_language.get())
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    ctx.worker.schedule_preparation(batch.id)
    return ctx.summary(batch)


@router.get("/batches/{batch_id}")
def fetch(ctx: Ctx, batch_id: str) -> dict[str, Any]:
    """Full state of a batch with its key figures."""
    return ctx.details(batch_id)


@router.delete("/batches/{batch_id}", status_code=204)
def delete(ctx: Ctx, batch_id: str) -> None:
    """Deletes a batch; 409 while documents are on their way to Paperless."""
    try:
        ctx.store.delete(batch_id)
    except BatchBusy as error:
        raise HTTPException(409, message_from(error)) from error


@router.put("/batches/{batch_id}/name")
def rename_batch(ctx: Ctx, batch_id: str, payload: NameInput) -> dict[str, Any]:
    """New batch name. After the import has started it is already in Paperless (title, source note)."""
    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(422, M("batch.name_missing"))
    with ctx.store.edit(batch_id) as batch:
        if batch.status in (BatchStatus.IMPORTING, BatchStatus.IMPORTED):
            raise HTTPException(409, M("batch.rename_too_late"))
        batch.name = name
    return ctx.summary(batch)


# Comes before the general image route, otherwise "content" would count as an unknown image kind there
@router.get("/batches/{batch_id}/pages/{page}/content")
def page_content(ctx: Ctx, batch_id: str, page: int, raw: bool = False) -> dict[str, Any]:
    """raw: the page without deskewing (the user has switched it off for this page)."""
    if not 1 <= page <= 9999:
        raise HTTPException(404)
    return content_of(ctx.store.image(batch_id, page, "large_raw" if raw else "large"))


@router.get("/batches/{batch_id}/pages/{page}/{kind}")
def image(ctx: Ctx, batch_id: str, page: int, kind: str) -> FileResponse:
    """Preview image of a page (kind: one of IMAGE_KINDS); cached by the browser, the images never change."""
    if kind not in IMAGE_KINDS or not 1 <= page <= 9999:
        raise HTTPException(404)
    file = ctx.store.image(batch_id, page, kind)
    if not file.is_file():
        raise HTTPException(404)
    # Images never change: the interface shows rotation and deletion marks via CSS
    return FileResponse(file, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
