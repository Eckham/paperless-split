"""FastAPI application: REST API under /api and the static web interface.

The app has no login of its own. Authentication is the job of a reverse proxy in front of it (see README).
Start: uvicorn app.main:create_app --factory
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import jobs, llm, pdf_ops
from .blank import content_box
from .config import AI_ACCESS, OPENAI_HOST, Settings
from .inbox import Inbox
from .llm import AiError
from .messages import M, current_language, language_from, message_from, translate, with_filenames
from .models import (
    NAME_MAX,
    Batch,
    BatchStatus,
    CropInput,
    DivideInput,
    DocStatus,
    ImportInput,
    NameInput,
    ReviewInput,
    ScanCreateInput,
    ScanDiscardInput,
    ScanRun,
    ScanStartInput,
    ScanState,
    SortInput,
    apply_review,
    build_documents,
    group_pages,
    is_uncertain,
    scan_begin,
    scan_key,
    scan_obstacle,
)
from .paperless import PaperlessClient, PaperlessError
from .scanner import ScannerError
from .store import IMAGE_KINDS, BatchBusy, BatchMissing, Store

log = logging.getLogger(__name__)

# Message of a failed connection check → what it is about (connections.ai.kind)
AI_PROBLEMS = {
    "ai.key_invalid": "key",
    "ai.no_permission": "key",
    "ai.model_missing": "model",
    "ai.no_vision": "model",
}

STATIC_DIR = Path(__file__).resolve().parent / "static"
GUARD_HEADER = "x-requested-with"
LANGUAGE_HEADER = "x-language"


class LocalizedResponse(JSONResponse):
    """JSON response in which every message (app/messages.py) is in the language of the request."""

    def render(self, content: Any) -> bytes:
        """Renders the content as JSON with every message translated."""
        return super().render(translate(jsonable_encoder(content), current_language.get()))


class LanguageMiddleware:
    """Remembers the language of the request (header X-Language, otherwise the default) for response and handlers.

    Pure ASGI middleware, mounted as the outermost one: this way the context variable applies to everything
    that handles the request, including the threads of the synchronous routes.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        """Sets the language for this request and passes it on."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        header = dict(scope.get("headers") or []).get(LANGUAGE_HEADER.encode(), b"")
        badge = current_language.set(language_from(header.decode("latin-1")))
        try:
            await self.app(scope, receive, send)
        finally:
            current_language.reset(badge)


class SizeLimit:
    """Limits the size of writing API calls even without Content-Length (chunked).

    The header alone is not enough: without it the app would read the whole body into a temporary file before
    any check applies. Here the bytes are counted while reading; whoever exceeds the limit gets 413. FastAPI
    passes an HTTPException from reading the body through unchanged (any other error there becomes a 400).
    """

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        """Passes the request on and answers 413 as soon as the body exceeds the limit."""
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        read_count = 0

        async def count_up():
            nonlocal read_count
            asgi_message = await receive()
            if asgi_message["type"] == "http.request":
                read_count += len(asgi_message.get("body", b""))
                if read_count > self.max_bytes:
                    raise HTTPException(413, M("api.too_large", mb=self.max_bytes // (1024 * 1024)))
            return asgi_message

        await self.app(scope, count_up, send)


def summary(batch: Batch, settings: Settings) -> dict[str, Any]:
    """Key figures of a batch for lists and headers."""
    if batch.documents:
        doc_total = len(batch.documents)
        pages_active = sum(len(d.pages) for d in batch.documents)
    else:
        valid = [g for g in group_pages(batch.pages) if not g[0].excluded and any(not s.removed for s in g)]
        doc_total = len(valid)
        pages_active = sum(1 for g in valid for s in g if not s.removed)
    deletion = batch.imported_at + timedelta(days=settings.retention_days) if batch.imported_at else None
    return {
        "id": batch.id,
        "name": batch.name,
        "mode": batch.mode,
        "created": batch.created,
        "status": batch.status,
        "error": batch.error,
        "source": batch.source,
        "source_file": batch.source_file,
        "pages_total": len(batch.pages) or sum(batch.source_pages) or (batch.scan.pages() if batch.scan else 0),
        "bundles": sum(1 for b in batch.scan.bundles if b.is_complete(batch.mode)) if batch.scan else 0,
        "scan_running": bool(batch.scan and batch.scan.run.running),
        "pages_active": pages_active,
        "deleted": sum(1 for s in batch.pages if s.removed),
        "documents": doc_total,
        "uncertain": sum(1 for i, s in enumerate(batch.pages) if i > 0 and not s.removed and is_uncertain(s)),
        "imported": sum(1 for d in batch.documents if d.status == DocStatus.IMPORTED),
        "problems": sum(1 for d in batch.documents if d.status in (DocStatus.DUPLICATE, DocStatus.FAILED)),
        "progress": batch.progress,
        # What the AI has cost for this batch: the split and, if it ran, the sort
        "ai_cost_usd": round(batch.ai.cost_usd + (batch.sort.cost_usd if batch.sort else 0.0), 4),
        "sort_running": bool(batch.sort and batch.sort.running),
        "ai_error": batch.ai.error,
        "imported_at": batch.imported_at,
        "deletion_at": deletion,
    }


def _origin_allowed(request: Request, origin: str, allowed: tuple[str, ...]) -> bool:
    """Tells whether a writing request may come from `origin`.

    With ALLOWED_ORIGINS only those origins count. Without, the origin must be the host the request was
    sent to (behind a reverse proxy: the forwarded host), i.e. the page the interface was loaded from.
    """
    if allowed:
        return origin in allowed
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host", "")).split(",")[0].strip()
    return bool(host) and urlsplit(origin).netloc.lower() == host.lower()


def create_app(settings: Settings | None = None, worker: jobs.Worker | None = None) -> FastAPI:
    """Builds the FastAPI app with all routes, middleware and the background worker.

    Args:
        settings: Settings to use instead of reading the environment (for tests).
        worker: Worker to use instead of a new one (for tests).
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request; the interface polls the scanner every few seconds
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = settings or Settings.from_env()
    store = Store(settings.data_dir)
    # Buffer uploads where the data lives (not in the container file system)
    tempfile.tempdir = str(store.tmp_dir)
    inbox = Inbox.from_settings(settings, store)
    worker = worker or jobs.Worker(settings, store, inbox=inbox)
    connection_cache: dict[str, Any] = {"when": 0.0, "value": None}
    scanner_device: dict[str, Any] = {}  # model and capacity do not change: read once

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        worker.start()
        yield
        worker.stop()

    app = FastAPI(
        title="PaperlessSplit",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        default_response_class=LocalizedResponse,
    )
    app.add_middleware(SizeLimit, max_bytes=settings.max_upload_mb * 1024 * 1024)

    # --- Protection and error handling ------------------------------------

    @app.middleware("http")
    async def guard_writes(request: Request, call_next):
        """Allows writing calls only from the app's own interface.

        Requires its own Origin (or one from ALLOWED_ORIGINS) and a custom header that foreign sites cannot
        set without CORS permission. Protects a session logged in through the reverse proxy.
        """
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin", "").rstrip("/")
            if origin and not _origin_allowed(request, origin, settings.allowed_origins):
                return LocalizedResponse({"detail": M("api.origin")}, status_code=403)
            if not request.headers.get(GUARD_HEADER):
                return LocalizedResponse({"detail": M("api.ui_only")}, status_code=403)
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > settings.max_upload_mb * 1024 * 1024:
                return LocalizedResponse({"detail": M("api.too_large", mb=settings.max_upload_mb)}, status_code=413)
        reply = await call_next(request)
        if not request.url.path.startswith("/api/"):
            # Interface: revalidate on every request (ETag). Otherwise the browser mixes old and new scripts after
            # an update, because it caches files without a directive at its own discretion.
            reply.headers["Cache-Control"] = "no-cache"
        return reply

    # Mounted last = outermost middleware: the language also applies to the responses of the middleware before it
    app.add_middleware(LanguageMiddleware)

    @app.exception_handler(BatchMissing)
    async def batch_missing(_: Request, __: BatchMissing) -> JSONResponse:
        return LocalizedResponse({"detail": M("batch.missing")}, status_code=404)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
        """Like FastAPI's default, but with a translated message (detail may be a message)."""
        detail = error.detail
        if error.status_code == 404 and detail == "Not Found":
            detail = M("api.not_found")
        if error.status_code == 204 or error.status_code == 304:
            return JSONResponse(None, status_code=error.status_code, headers=error.headers)
        return LocalizedResponse({"detail": detail}, status_code=error.status_code, headers=error.headers)

    def load_in_status(batch_id: str, *allowed: BatchStatus) -> Batch:
        batch = store.load(batch_id)
        if batch.status not in allowed:
            raise HTTPException(409, M("batch.wrong_state"))
        return batch

    # --- Batches ----------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, str]:
        """Liveness check for the container health check."""
        return {"status": "ok"}

    @app.get("/api/batches")
    def listing() -> list[dict[str, Any]]:
        """All batches with their key figures, newest first."""
        return [summary(s, settings) for s in store.all()]

    @app.post("/api/batches", status_code=201)
    def upload_pdf(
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
            batch = store.create_from_files(
                name, mode, back_reversed, staging, figures, language=current_language.get()
            )
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        worker.schedule_preparation(batch.id)
        return summary(batch, settings)

    @app.get("/api/batches/{batch_id}")
    def fetch(batch_id: str) -> dict[str, Any]:
        """Full state of a batch with its key figures."""
        batch = store.load(batch_id)
        return {**batch.model_dump(mode="json"), "metrics": summary(batch, settings)}

    @app.delete("/api/batches/{batch_id}", status_code=204)
    def delete(batch_id: str) -> None:
        """Deletes a batch; 409 while documents are on their way to Paperless."""
        try:
            store.delete(batch_id)
        except BatchBusy as error:
            raise HTTPException(409, message_from(error)) from error

    @app.put("/api/batches/{batch_id}/name")
    def rename_batch(batch_id: str, payload: NameInput) -> dict[str, Any]:
        """New batch name. After the import has started it is already in Paperless (title, source note)."""
        name = " ".join(payload.name.split())
        if not name:
            raise HTTPException(422, M("batch.name_missing"))
        with store.edit(batch_id) as batch:
            if batch.status in (BatchStatus.IMPORTING, BatchStatus.IMPORTED):
                raise HTTPException(409, M("batch.rename_too_late"))
            batch.name = name
        return summary(batch, settings)

    def content_of(file: Path) -> dict[str, Any]:
        """Suggestion for the crop: frame around the content of the page, None if there is nothing to cut off."""
        if not file.is_file():
            raise HTTPException(404)
        with Image.open(file) as image:
            image.draft("L", (800, 800))  # decode the JPEG downscaled right away
            return {"crop": content_box(image)}

    # Comes before the general image route, otherwise "content" would count as an unknown image kind there
    @app.get("/api/batches/{batch_id}/pages/{page}/content")
    def page_content(batch_id: str, page: int, raw: bool = False) -> dict[str, Any]:
        """raw: the page without deskewing (the user has switched it off for this page)."""
        if not 1 <= page <= 9999:
            raise HTTPException(404)
        return content_of(store.image(batch_id, page, "large_raw" if raw else "large"))

    @app.get("/api/batches/{batch_id}/pages/{page}/{kind}")
    def image(batch_id: str, page: int, kind: str) -> FileResponse:
        """Preview image of a page (kind: one of IMAGE_KINDS); cached by the browser, the images never change."""
        if kind not in IMAGE_KINDS or not 1 <= page <= 9999:
            raise HTTPException(404)
        file = store.image(batch_id, page, kind)
        if not file.is_file():
            raise HTTPException(404)
        # Images never change: the interface shows rotation and deletion marks via CSS
        return FileResponse(file, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    # --- Scanning ---------------------------------------------------------

    def scanner_state() -> dict[str, Any]:
        """State of the scanner for the interface. Queries the device on every call."""
        if not settings.scanner_url:
            return {"configured": False}
        state: dict[str, Any] = {
            "configured": True,
            "reachable": False,
            "url": settings.scanner_url,
            "model": scanner_device.get("model", ""),
            "capacity": scanner_device.get("capacity"),
            "flatbed": scanner_device.get("flatbed", False),
            "ready": False,
            "feeder": "unknown",
            "scanning_batch": worker.scan_batch(),
            "message": "",
        }
        client = worker.scanner()
        try:
            if not scanner_device:
                capabilities = client.capabilities()
                scanner_device.update(
                    model=capabilities.model, capacity=capabilities.capacity, flatbed=capabilities.flatbed
                )
                state.update(scanner_device)
            device = client.state()
            state.update(reachable=True, ready=device.ready, feeder=device.feeder)
        except ScannerError as error:
            state["message"] = message_from(error)
        finally:
            client.close()
        return state

    @app.get("/api/scanner")
    def scanner() -> dict[str, Any]:
        """State of the scanner; queries the device on every call."""
        return scanner_state()

    @app.post("/api/scans", status_code=201)
    def create_scan(payload: ScanCreateInput) -> dict[str, Any]:
        """Creates a batch that is filled at the scanner."""
        if not settings.scanner_url:
            raise HTTPException(409, M("scan.no_scanner"))
        name = " ".join(payload.name.split())
        if not name:
            raise HTTPException(422, M("batch.name_missing"))
        batch = store.create(name, payload.mode, payload.back_reversed, current_language.get())
        batch.source = "scanner"
        batch.status = BatchStatus.SCAN
        batch.scan = ScanState(
            color=settings.scan_color if payload.color is None else payload.color,
            dpi=payload.dpi or settings.scan_dpi,
        )
        store.save(batch)
        return summary(batch, settings)

    @app.post("/api/batches/{batch_id}/scan/start", status_code=202)
    def start_scan(batch_id: str, payload: ScanStartInput) -> dict[str, Any]:
        """Starts a scan pass for one side of the next or current bundle."""
        with store.edit(batch_id) as batch:
            if batch.status != BatchStatus.SCAN or batch.scan is None:
                raise HTTPException(409, M("scan.not_scanning"))
            if batch.scan.run.running:
                raise HTTPException(409, M("scan.already_running"))
            if batch.scan.pages() >= settings.max_pages:
                raise HTTPException(409, M("scan.limit", max=settings.max_pages))
            try:
                scan_begin(batch, payload.side, payload.source)
            except ValueError as error:
                raise HTTPException(409, message_from(error)) from error
            if not worker.schedule_scan(batch_id):
                raise HTTPException(409, M("scan.other_batch"))
            batch.scan.run = ScanRun(side=payload.side, source=payload.source, running=True)
        return fetch(batch_id)

    @app.post("/api/batches/{batch_id}/scan/cancel", status_code=202)
    def cancel_scan(batch_id: str) -> dict[str, Any]:
        """Asks the running scan pass to stop after the current page."""
        with store.edit(batch_id) as batch:
            if batch.status != BatchStatus.SCAN or batch.scan is None or not batch.scan.run.running:
                raise HTTPException(409, M("scan.not_running"))
            batch.scan.run.cancel = True
        return fetch(batch_id)

    @app.post("/api/batches/{batch_id}/scan/discard")
    def discard_scan(batch_id: str, payload: ScanDiscardInput) -> dict[str, Any]:
        """Discards back sides, the last page or the last bundle of a scan."""
        try:
            jobs.discard_scan(store, batch_id, payload.what)
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error
        return fetch(batch_id)

    @app.post("/api/batches/{batch_id}/scan/finish", status_code=202)
    def finish_scan(batch_id: str) -> dict[str, Any]:
        """Ends scanning and starts preparing the batch."""
        with store.edit(batch_id) as batch:
            if batch.status != BatchStatus.SCAN or batch.scan is None:
                raise HTTPException(409, M("scan.not_scanning"))
            obstacle = scan_obstacle(batch)
            if obstacle:
                raise HTTPException(409, obstacle)
            # Empty bundles (a scan without a page) are dropped; the preparation builds the PDFs in the background
            batch.scan.bundles = [b for b in batch.scan.bundles if b.front]
            batch.scan.run = ScanRun()
            batch.source_pages = [b.front + b.back for b in batch.scan.bundles]
            batch.status = BatchStatus.PREPARING
        worker.schedule_preparation(batch_id)
        return summary(store.load(batch_id), settings)

    def scan_file(batch_id: str, bundle: int, side: str, page: int, kind: str) -> FileResponse:
        try:
            file = store.scan_image(batch_id, bundle, side, page, kind)
        except ValueError:
            raise HTTPException(404) from None
        if not file.is_file():
            raise HTTPException(404)
        # After "discard" the same number can mean a different image: do not cache
        return FileResponse(file, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/batches/{batch_id}/scan/{bundle}/{side}/{page}")
    def scan_image(batch_id: str, bundle: int, side: str, page: int) -> FileResponse:
        """Thumbnail of a scanned page."""
        return scan_file(batch_id, bundle, side, page, "thumb")

    @app.get("/api/batches/{batch_id}/scan/{bundle}/{side}/{page}/full")
    def scan_image_full(batch_id: str, bundle: int, side: str, page: int) -> FileResponse:
        """The scanned page as the scanner delivered it (for the large view)."""
        return scan_file(batch_id, bundle, side, page, "full")

    @app.put("/api/batches/{batch_id}/scan/{bundle}/{side}/{page}/crop")
    def set_scan_crop(batch_id: str, bundle: int, side: str, page: int, payload: CropInput) -> dict[str, Any]:
        """Sets or removes the crop of a scanned page."""
        with store.edit(batch_id) as batch:
            scan = batch.scan
            if batch.status != BatchStatus.SCAN or scan is None:
                raise HTTPException(409, M("scan.not_scanning"))
            existing = side in ("front", "back") and 1 <= bundle <= len(scan.bundles)
            if not existing or not 1 <= page <= getattr(scan.bundles[bundle - 1], side):
                raise HTTPException(404, M("page.missing"))
            key = scan_key(bundle, side, page)
            if payload.crop:
                scan.crops[key] = payload.crop
            else:
                scan.crops.pop(key, None)
        return fetch(batch_id)

    @app.get("/api/batches/{batch_id}/scan/{bundle}/{side}/{page}/content")
    def scan_content(batch_id: str, bundle: int, side: str, page: int) -> dict[str, Any]:
        """Suggested crop for a scanned page: the frame around its content."""
        try:
            return content_of(store.scan_image(batch_id, bundle, side, page, "full"))
        except ValueError:
            raise HTTPException(404) from None

    # --- Review -----------------------------------------------------------

    @app.put("/api/batches/{batch_id}/review")
    def save_review(batch_id: str, payload: ReviewInput) -> dict[str, Any]:
        """Saves the user's review as the page list the interface keeps.

        Covers split points, rotation, deletion marks, titles, crops, deskewing, contrast and the
        AI-confirmed flag.
        """
        with store.edit(batch_id) as batch:
            if batch.status != BatchStatus.REVIEW:
                raise HTTPException(409, M("review.not_in_review"))
            try:
                apply_review(batch, payload)
            except ValueError as error:
                raise HTTPException(422, message_from(error)) from error
            # The message of a sort without effect (failed, nothing to do) is settled with the first
            # change after it
            if batch.sort and not batch.sort.before:
                batch.sort.error = ""
                batch.sort.unchanged = False
            return summary(batch, settings)

    @app.post("/api/batches/{batch_id}/analyze", status_code=202)
    def start_analysis(batch_id: str) -> dict[str, Any]:
        """Runs the AI split again, with reasons in the language of this request."""
        with store.edit(batch_id) as batch:
            if batch.status != BatchStatus.REVIEW:
                raise HTTPException(409, M("analysis.review_only"))
            batch.status = BatchStatus.ANALYZING
            batch.language = current_language.get()  # reasons in the language used for the new analysis
            batch.ai.error = ""
        worker.schedule_analysis(batch_id)
        return summary(store.load(batch_id), settings)

    @app.post("/api/batches/{batch_id}/sort", status_code=202)
    def start_sort(batch_id: str, payload: SortInput | None = None) -> dict[str, Any]:
        """AI sort: put the pages into reading order by content and turn them upright, then split again.

        With `from_page` and `to_page` only the pages in between; everything else in the batch stays as it is.
        """
        payload = payload or SortInput()
        try:
            jobs.begin_sort(store, batch_id, payload.from_page, payload.to_page, current_language.get())
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error
        worker.schedule_sort(batch_id)
        return summary(store.load(batch_id), settings)

    @app.post("/api/batches/{batch_id}/sort/undo")
    def undo_sort(batch_id: str) -> dict[str, Any]:
        """Restores the batch as it was before the last AI sort."""
        try:
            jobs.undo_sort(store, batch_id)
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error
        return fetch(batch_id)

    @app.get("/api/batches/{batch_id}/divide")
    def divide_preview(batch_id: str, before_page: int) -> dict[str, Any]:
        """For the confirmation before dividing: how many pages stay and go, and what the new batch is called."""
        try:
            return jobs.divide_preview(store, batch_id, before_page)
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error

    @app.post("/api/batches/{batch_id}/divide", status_code=201)
    def parts(batch_id: str, payload: DivideInput) -> dict[str, Any]:
        """Divides the batch before a page: the pages from there on become a batch of their own in review."""
        try:
            new = jobs.divide_batch(store, batch_id, payload.before_page)
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error
        return {"batch": fetch(batch_id), "doc_start": summary(new, settings)}

    # --- Import -----------------------------------------------------------

    @app.post("/api/batches/{batch_id}/import", status_code=202)
    def start_import(batch_id: str, payload: ImportInput) -> dict[str, Any]:
        """Builds the documents from the review and starts the import into Paperless."""
        with store.edit(batch_id) as batch:
            if batch.status != BatchStatus.REVIEW:
                raise HTTPException(409, M("import.review_only"))
            documents = build_documents(batch.pages)
            if not documents:
                raise HTTPException(422, M("import.no_documents"))
            batch.documents = documents
            batch.tag_mode = payload.tag_mode
            batch.status = BatchStatus.IMPORTING
        worker.schedule_import(batch_id)
        return summary(store.load(batch_id), settings)

    @app.post("/api/batches/{batch_id}/documents/{no}/retry", status_code=202)
    def retry(batch_id: str, no: int) -> dict[str, Any]:
        """Imports one failed document again."""
        load_in_status(batch_id, BatchStatus.IMPORTING)
        try:
            jobs.retry_document(store, batch_id, no)
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error
        worker.schedule_import(batch_id)
        return summary(store.load(batch_id), settings)

    # --- Inbox folder -----------------------------------------------------

    def inbox_state() -> dict[str, Any]:
        if inbox is None:
            return {"active": False, "folder": "", "share": "", "settle_s": 0, "waiting": 0, "rejected": []}
        return inbox.state()

    @app.get("/api/inbox")
    def inbox_dir() -> dict[str, Any]:
        """State of the inbox folder: files that are still arriving and rejected files with the reason."""
        return inbox_state()

    @app.post("/api/inbox/cleanup")
    def clear_rejected() -> dict[str, int]:
        """Deletes the rejected files of the inbox folder."""
        if inbox is None:
            raise HTTPException(409, M("inbox.not_configured"))
        return {"deleted": inbox.clear_rejected()}

    # --- Settings and status ----------------------------------------------

    def check_connections() -> dict[str, Any]:
        paperless: dict[str, Any] = {"ok": False, "message": "", "version": ""}
        if not settings.paperless_api_token:
            paperless["message"] = M("status.no_token")
        else:
            client = PaperlessClient(settings.paperless_base_url, settings.paperless_api_token)
            try:
                paperless.update(client.connection(), ok=True)
            except PaperlessError as error:
                paperless["message"] = message_from(error)
            finally:
                client.close()

        # kind: what a failed check is about, for the badge in the settings ("key", "model" or "")
        ai: dict[str, Any] = {"ok": False, "message": "", "kind": ""}
        if not settings.ai_ready:
            code = "status.no_address" if settings.ai_provider == "ollama" else "status.no_key"
            ai["message"] = M(code, variable=AI_ACCESS[settings.ai_provider])
        else:
            try:
                llm.create(settings).check()
                ai["ok"] = True
            except AiError as error:
                ai["message"] = message_from(error)
                ai["kind"] = AI_PROBLEMS.get(getattr(ai["message"], "code", ""), "")
            except Exception:
                log.exception("Checking the AI provider failed")
                ai["message"] = M("ai.unexpected_analysis")
        return {"paperless": paperless, "ai": ai, "checked_at": datetime.now().astimezone()}

    def ai_settings() -> dict[str, Any]:
        """What the interface shows about the AI: provider, model and where the page images go."""
        host = ""  # Anthropic: the provider's own service
        if settings.ai_provider == "openai":
            host = urlsplit(settings.openai_base_url).netloc or OPENAI_HOST
        elif settings.ai_provider == "ollama":
            host = urlsplit(settings.ollama_base_url).netloc
        return {
            "ai_provider": settings.ai_provider,
            "ai_host": host,
            "ai_free": settings.ai_free,
            "model": settings.model,
        }

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        """Fixed settings the interface needs in every view (without the connection check)."""
        return {
            "paperless_public_url": settings.paperless_public_url,
            "paperless_gpt_url": settings.paperless_gpt_url,
            **ai_settings(),
            "tag_manual": settings.tag_manual,
            "tag_auto": settings.tag_auto,
            "default_tag_mode": settings.default_tag_mode,
            "note_enabled": settings.note_enabled,
            # In the language of the instance, because that is what arrives in Paperless
            "note_label": str(M("import.note_label")),
            "default_title": str(M("import.default_title", name="{name}", no="{no}")),
            "retention_days": settings.retention_days,
            "blank_threshold": settings.blank_threshold,
            "max_upload_mb": settings.max_upload_mb,
            "max_pages": settings.max_pages,
            "scanner": bool(settings.scanner_url),
            "scan_dpi": settings.scan_dpi,
            "scan_color": settings.scan_color,
            "inbox": inbox is not None,
            "deskew": settings.deskew,
            "contrast": settings.contrast,
        }

    @app.get("/api/status")
    def status(recheck: bool = False) -> dict[str, Any]:
        """Connection checks (cached for five minutes unless `recheck`), settings, storage and costs."""
        if recheck or connection_cache["value"] is None or time.monotonic() - connection_cache["when"] > 300:
            connection_cache["value"] = check_connections()
            connection_cache["when"] = time.monotonic()
        month = datetime.now().strftime("%Y-%m")
        ledger = store.costs()
        return {
            "connections": connection_cache["value"],
            "scanner": scanner_state(),
            "inbox": inbox_state(),
            "deskew": settings.deskew,
            "deskew_min": settings.deskew_min,
            "deskew_max": settings.deskew_max,
            "contrast": settings.contrast,
            "contrast_min": settings.contrast_min,
            "scan_dpi": settings.scan_dpi,
            "scan_color": settings.scan_color,
            "paperless_base_url": settings.paperless_base_url,
            "paperless_public_url": settings.paperless_public_url,
            **ai_settings(),
            "effort": settings.effort,
            "ollama_num_ctx": settings.ollama_num_ctx if settings.ai_provider == "ollama" else None,
            "prices": list(settings.prices),
            "window": settings.window,
            "overlap": settings.overlap,
            "image_px": settings.image_px,
            "cost_limit_usd": settings.cost_limit_usd,
            "blank_threshold": settings.blank_threshold,
            "tag_manual": settings.tag_manual,
            "tag_auto": settings.tag_auto,
            "default_tag_mode": settings.default_tag_mode,
            "note_enabled": settings.note_enabled,
            # In the language of the instance, because that is what arrives in Paperless
            "note_label": str(M("import.note_label")),
            "default_title": str(M("import.default_title", name="{name}", no="{no}")),
            "retention_days": settings.retention_days,
            "max_upload_mb": settings.max_upload_mb,
            "max_pages": settings.max_pages,
            "used_bytes": store.used_bytes(),
            "batch_count": len(store.all()),
            "costs_month": {"month": month, **ledger.get(month, {"usd": 0.0, "analyses": 0, "pages": 0})},
            "costs_total_usd": round(sum(e["usd"] for e in ledger.values()), 4),
        }

    @app.post("/api/cleanup")
    def clean_up() -> dict[str, int]:
        """Deletes all imported batches now, without waiting for the retention period."""
        return {"deleted": jobs.clean_up(store, settings, immediately=True)}

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
    def unknown(rest: str) -> JSONResponse:
        return LocalizedResponse({"detail": M("api.unknown_path")}, status_code=404)

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app
