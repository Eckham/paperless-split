"""FastAPI application: wires the REST API under /api (app/api/) and the static web interface together.

The app has no login of its own. Authentication is the job of a reverse proxy in front of it (see README).
Start: uvicorn app.main:create_app --factory
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import jobs
from .api import batches, importing, review, scan, system
from .api.context import AppContext
from .config import Settings
from .inbox import Inbox
from .messages import M, current_language, language_from, translate
from .store import BatchMissing, Store

log = logging.getLogger(__name__)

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
    app.state.ctx = AppContext(settings=settings, store=store, worker=worker, inbox=inbox)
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

    # Order matters within a router (see app/api/batches.py); the catch-all route below comes last
    for module in (batches, scan, review, importing, system):
        app.include_router(module.router)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"], include_in_schema=False)
    def unknown(rest: str) -> JSONResponse:
        return LocalizedResponse({"detail": M("api.unknown_path")}, status_code=404)

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app
