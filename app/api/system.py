"""Inbox folder, settings, connection status and clean-up."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Response

from .. import jobs, llm
from ..config import AI_ACCESS, OPENAI_HOST
from ..llm import AiError
from ..locales import LANGUAGES, ui_catalog
from ..messages import M, message_from
from ..paperless import PaperlessClient, PaperlessError
from .context import AppContext, Ctx
from .scan import scanner_state

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# Message of a failed connection check → what it is about (connections.ai.kind)
AI_PROBLEMS = {
    "ai.key_invalid": "key",
    "ai.no_permission": "key",
    "ai.model_missing": "model",
    "ai.no_vision": "model",
}


# --- Inbox folder ---------------------------------------------------------


def inbox_state(ctx: AppContext) -> dict[str, Any]:
    """State of the inbox folder, or an inactive one if none is configured."""
    if ctx.inbox is None:
        return {"active": False, "folder": "", "share": "", "settle_s": 0, "waiting": 0, "rejected": []}
    return ctx.inbox.state()


@router.get("/inbox")
def inbox_dir(ctx: Ctx) -> dict[str, Any]:
    """State of the inbox folder: files that are still arriving and rejected files with the reason."""
    return inbox_state(ctx)


@router.post("/inbox/cleanup")
def clear_rejected(ctx: Ctx) -> dict[str, int]:
    """Deletes the rejected files of the inbox folder."""
    if ctx.inbox is None:
        raise HTTPException(409, M("inbox.not_configured"))
    return {"deleted": ctx.inbox.clear_rejected()}


# --- Settings and status --------------------------------------------------


def check_connections(ctx: AppContext) -> dict[str, Any]:
    """Checks the connections to Paperless and to the AI provider."""
    settings = ctx.settings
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


def ai_settings(ctx: AppContext) -> dict[str, Any]:
    """What the interface shows about the AI: provider, model and where the page images go."""
    settings = ctx.settings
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


@router.get("/config")
def config(ctx: Ctx) -> dict[str, Any]:
    """Fixed settings the interface needs in every view (without the connection check)."""
    settings = ctx.settings
    return {
        "paperless_public_url": settings.paperless_public_url,
        "paperless_gpt_url": settings.paperless_gpt_url,
        **ai_settings(ctx),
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
        "inbox": ctx.inbox is not None,
        "deskew": settings.deskew,
        "contrast": settings.contrast,
        # Languages of the interface (locales/), for the switch and to pick the browser's language
        "languages": [{"code": c, "name": lang.name, "locale": lang.locale} for c, lang in LANGUAGES.items()],
    }


@router.get("/locales/{code}")
def locale_texts(code: str) -> Response:
    """Interface texts of a language (locales/<code>/ui.json), fetched by the browser before it draws."""
    if code not in LANGUAGES:
        raise HTTPException(404, M("api.not_found"))
    # Revalidated like the interface's own files, so an update brings new texts at once
    return Response(ui_catalog(code), media_type="application/json", headers={"Cache-Control": "no-cache"})


@router.get("/status")
def status(ctx: Ctx, recheck: bool = False) -> dict[str, Any]:
    """Connection checks (cached for five minutes unless `recheck`), settings, storage and costs."""
    settings, store, cache = ctx.settings, ctx.store, ctx.connection_cache
    if recheck or cache["value"] is None or time.monotonic() - cache["when"] > 300:
        cache["value"] = check_connections(ctx)
        cache["when"] = time.monotonic()
    month = datetime.now().strftime("%Y-%m")
    ledger = store.costs()
    return {
        "connections": cache["value"],
        "scanner": scanner_state(ctx),
        "inbox": inbox_state(ctx),
        "deskew": settings.deskew,
        "deskew_min": settings.deskew_min,
        "deskew_max": settings.deskew_max,
        "contrast": settings.contrast,
        "contrast_min": settings.contrast_min,
        "scan_dpi": settings.scan_dpi,
        "scan_color": settings.scan_color,
        "paperless_base_url": settings.paperless_base_url,
        "paperless_public_url": settings.paperless_public_url,
        **ai_settings(ctx),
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


@router.post("/cleanup")
def clean_up(ctx: Ctx) -> dict[str, int]:
    """Deletes all imported batches now, without waiting for the retention period."""
    return {"deleted": jobs.clean_up(ctx.store, ctx.settings, immediately=True)}
