"""Scanning: scanner state, scan batches, passes, discarding, scanned pages and their crop."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .. import jobs
from ..messages import M, current_language, message_from
from ..models import (
    BatchStatus,
    ScanRun,
    ScanState,
    scan_begin,
    scan_key,
    scan_obstacle,
)
from ..scanner import ScannerError
from .context import AppContext, Ctx, content_of
from .schemas import CropInput, ScanCreateInput, ScanDiscardInput, ScanStartInput

router = APIRouter(prefix="/api")


def scanner_state(ctx: AppContext) -> dict[str, Any]:
    """State of the scanner for the interface. Queries the device on every call."""
    settings, device_info = ctx.settings, ctx.scanner_device
    if not settings.scanner_url:
        return {"configured": False}
    state: dict[str, Any] = {
        "configured": True,
        "reachable": False,
        "url": settings.scanner_url,
        "model": device_info.get("model", ""),
        "capacity": device_info.get("capacity"),
        "flatbed": device_info.get("flatbed", False),
        "ready": False,
        "feeder": "unknown",
        "scanning_batch": ctx.worker.scan_batch(),
        "message": "",
    }
    client = ctx.worker.scanner()
    try:
        if not device_info:
            capabilities = client.capabilities()
            device_info.update(model=capabilities.model, capacity=capabilities.capacity, flatbed=capabilities.flatbed)
            state.update(device_info)
        device = client.state()
        state.update(reachable=True, ready=device.ready, feeder=device.feeder)
    except ScannerError as error:
        state["message"] = message_from(error)
    finally:
        client.close()
    return state


@router.get("/scanner")
def scanner(ctx: Ctx) -> dict[str, Any]:
    """State of the scanner; queries the device on every call."""
    return scanner_state(ctx)


@router.post("/scans", status_code=201)
def create_scan(ctx: Ctx, payload: ScanCreateInput) -> dict[str, Any]:
    """Creates a batch that is filled at the scanner."""
    settings = ctx.settings
    if not settings.scanner_url:
        raise HTTPException(409, M("scan.no_scanner"))
    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(422, M("batch.name_missing"))
    batch = ctx.store.create(name, payload.mode, payload.back_reversed, current_language.get())
    batch.source = "scanner"
    batch.status = BatchStatus.SCAN
    batch.scan = ScanState(
        color=settings.scan_color if payload.color is None else payload.color,
        dpi=payload.dpi or settings.scan_dpi,
    )
    ctx.store.save(batch)
    return ctx.summary(batch)


@router.post("/batches/{batch_id}/scan/start", status_code=202)
def start_scan(ctx: Ctx, batch_id: str, payload: ScanStartInput) -> dict[str, Any]:
    """Starts a scan pass for one side of the next or current bundle."""
    with ctx.store.edit(batch_id) as batch:
        if batch.status != BatchStatus.SCAN or batch.scan is None:
            raise HTTPException(409, M("scan.not_scanning"))
        if batch.scan.run.running:
            raise HTTPException(409, M("scan.already_running"))
        if batch.scan.pages() >= ctx.settings.max_pages:
            raise HTTPException(409, M("scan.limit", max=ctx.settings.max_pages))
        try:
            scan_begin(batch, payload.side, payload.source)
        except ValueError as error:
            raise HTTPException(409, message_from(error)) from error
        if not ctx.worker.schedule_scan(batch_id):
            raise HTTPException(409, M("scan.other_batch"))
        batch.scan.run = ScanRun(side=payload.side, source=payload.source, running=True)
    return ctx.details(batch_id)


@router.post("/batches/{batch_id}/scan/cancel", status_code=202)
def cancel_scan(ctx: Ctx, batch_id: str) -> dict[str, Any]:
    """Asks the running scan pass to stop after the current page."""
    with ctx.store.edit(batch_id) as batch:
        if batch.status != BatchStatus.SCAN or batch.scan is None or not batch.scan.run.running:
            raise HTTPException(409, M("scan.not_running"))
        batch.scan.run.cancel = True
    return ctx.details(batch_id)


@router.post("/batches/{batch_id}/scan/discard")
def discard_scan(ctx: Ctx, batch_id: str, payload: ScanDiscardInput) -> dict[str, Any]:
    """Discards back sides, the last page or the last bundle of a scan."""
    try:
        jobs.discard_scan(ctx.store, batch_id, payload.what)
    except ValueError as error:
        raise HTTPException(409, message_from(error)) from error
    return ctx.details(batch_id)


@router.post("/batches/{batch_id}/scan/finish", status_code=202)
def finish_scan(ctx: Ctx, batch_id: str) -> dict[str, Any]:
    """Ends scanning and starts preparing the batch."""
    with ctx.store.edit(batch_id) as batch:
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
    ctx.worker.schedule_preparation(batch_id)
    return ctx.summary(ctx.store.load(batch_id))


def scan_file(ctx: AppContext, batch_id: str, bundle: int, side: str, page: int, kind: str) -> FileResponse:
    """A stored image of a scanned page, never cached."""
    try:
        file = ctx.store.scan_image(batch_id, bundle, side, page, kind)
    except ValueError:
        raise HTTPException(404) from None
    if not file.is_file():
        raise HTTPException(404)
    # After "discard" the same number can mean a different image: do not cache
    return FileResponse(file, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/batches/{batch_id}/scan/{bundle}/{side}/{page}")
def scan_image(ctx: Ctx, batch_id: str, bundle: int, side: str, page: int) -> FileResponse:
    """Thumbnail of a scanned page."""
    return scan_file(ctx, batch_id, bundle, side, page, "thumb")


@router.get("/batches/{batch_id}/scan/{bundle}/{side}/{page}/full")
def scan_image_full(ctx: Ctx, batch_id: str, bundle: int, side: str, page: int) -> FileResponse:
    """The scanned page as the scanner delivered it (for the large view)."""
    return scan_file(ctx, batch_id, bundle, side, page, "full")


@router.put("/batches/{batch_id}/scan/{bundle}/{side}/{page}/crop")
def set_scan_crop(ctx: Ctx, batch_id: str, bundle: int, side: str, page: int, payload: CropInput) -> dict[str, Any]:
    """Sets or removes the crop of a scanned page."""
    with ctx.store.edit(batch_id) as batch:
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
    return ctx.details(batch_id)


@router.get("/batches/{batch_id}/scan/{bundle}/{side}/{page}/content")
def scan_content(ctx: Ctx, batch_id: str, bundle: int, side: str, page: int) -> dict[str, Any]:
    """Suggested crop for a scanned page: the frame around its content."""
    try:
        return content_of(ctx.store.scan_image(batch_id, bundle, side, page, "full"))
    except ValueError:
        raise HTTPException(404) from None
