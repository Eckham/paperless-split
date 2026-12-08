"""Scanning: run passes at the device, store pages, discard them again."""

from __future__ import annotations

import io
import logging
import os
import shutil
from pathlib import Path

from PIL import Image

from ..config import Settings
from ..imaging import pdf_ops
from ..messages import M, Text, message_from
from ..models import Batch, BatchStatus, ScanRun, scan_key
from ..scanner import (
    FEEDER_EMPTY,
    FEEDER_JAM,
    FEEDER_OPEN,
    OUTCOME_BUSY,
    OUTCOME_EMPTY,
    OUTCOME_ERROR,
    OUTCOME_JAM,
    SOURCE_FLATBED,
    ScannerClient,
    ScannerError,
    ScanSettings,
    feeder_message,
)
from ..store import BatchMissing, Store
from ._common import OUTCOME_CANCELLED, OUTCOME_LIMIT, SCAN_THUMB_PX

log = logging.getLogger(__name__)


# --- Scanning --------------------------------------------------------------


def scan_side(store: Store, settings: Settings, scanner: ScannerClient, batch_id: str) -> None:
    """Scans one pass (front or back sides) into the last bundle of the batch.

    Every page is saved and counted immediately. If the pass ends with a problem, the pages are kept;
    outcome and message are in batch.scan.run afterwards.
    """
    # Read under the lock: the call that scheduled the pass may still be saving its state
    with store.edit(batch_id) as batch:
        scan = batch.scan
    if batch.status != BatchStatus.SCAN or scan is None or not scan.run.running or not scan.bundles:
        return
    side, no = scan.run.side, len(scan.bundles)
    flatbed = scan.run.source == SOURCE_FLATBED
    outcome, message, job, new = "", "", None, 0
    try:
        device = scanner.state()
        if not flatbed and device.feeder == FEEDER_EMPTY:
            # The device would accept the job and then abort it itself: better to say right away what is wrong
            raise ScannerError(OUTCOME_EMPTY, M("scanner.no_paper"))
        if not flatbed and device.feeder in (FEEDER_JAM, FEEDER_OPEN):
            raise ScannerError(OUTCOME_JAM, M("scan.feeder_fix", message=feeder_message(device.feeder)))
        if not device.ready:
            raise ScannerError(OUTCOME_BUSY, M("scanner.busy"))
        job = scanner.launch(ScanSettings(color=scan.color, dpi=scan.dpi, source=scan.run.source))
        while True:
            current = store.load(batch_id).scan
            if current.run.cancel:
                outcome, message = OUTCOME_CANCELLED, M("scan.cancelled")
                break
            if current.pages() >= settings.max_pages:
                outcome = OUTCOME_LIMIT
                message = M("scan.limit", max=settings.max_pages)
                break
            data = scanner.next_page(job)
            if data is None:
                break
            page = getattr(current.bundles[no - 1], side) + 1
            _save_scan_page(
                data,
                store.scan_image(batch_id, no, side, page, "full"),
                store.scan_image(batch_id, no, side, page, "thumb"),
            )
            with store.edit(batch_id) as s:
                setattr(s.scan.bundles[no - 1], side, page)
            new += 1
        if outcome:
            scanner.abort(job)
        else:
            outcome, message = _scan_end(scanner, job, new, flatbed)
    except ScannerError as error:
        outcome, message = error.outcome, message_from(error)
        if job:
            scanner.abort(job)
    except BatchMissing:
        if job:
            scanner.abort(job)
        raise
    except Exception:
        log.exception("Scan for batch %s failed", batch_id)
        outcome, message = OUTCOME_ERROR, M("scan.unexpected")
        if job:
            scanner.abort(job)
    with store.edit(batch_id) as s:
        s.scan.run.running = False
        s.scan.run.cancel = False
        s.scan.run.outcome, s.scan.run.message = outcome, message


def _scan_end(scanner: ScannerClient, job: str, new: int, flatbed: bool = False) -> tuple[str, Text]:
    """Why the scanner delivers no further page: feeder empty (the normal case) or a problem.

    The flatbed delivers exactly one page; the feeder does not matter there.
    """
    if flatbed:
        return ("", "") if new else (OUTCOME_ERROR, M("scan.flatbed_empty"))
    try:
        device = scanner.state()
        if device.feeder in (FEEDER_JAM, FEEDER_OPEN):
            return OUTCOME_JAM, feeder_message(device.feeder)
        state = scanner.job_state(job)
    except ScannerError:
        state = None
    if new == 0:
        return OUTCOME_EMPTY, M("scan.no_sheet")
    if state is not None and state.condition in ("Aborted", "Canceled"):
        reason = ", ".join(state.reasons) or state.condition
        return OUTCOME_JAM, M("scan.ended_early", reason=reason)
    return "", ""


def _save_scan_page(data: bytes, full: Path, thumb: Path) -> None:
    """Stores the page unchanged and next to it a thumbnail for the scan view."""
    full.parent.mkdir(parents=True, exist_ok=True)
    temp = full.with_suffix(".tmp")
    temp.write_bytes(data)
    os.replace(temp, full)
    with Image.open(io.BytesIO(data)) as image:
        image.draft("RGB", (SCAN_THUMB_PX, SCAN_THUMB_PX))  # decode the JPEG downscaled right away
        small = image.convert("RGB")
        small.thumbnail((SCAN_THUMB_PX, SCAN_THUMB_PX), Image.Resampling.LANCZOS)
        small.save(thumb, "JPEG", quality=72, optimize=True)


def discard_scan(store: Store, batch_id: str, what: str) -> None:
    """Discards the back sides ("back"), the last page ("page", flatbed only) or everything ("bundle").

    Applies to the last bundle. Crops of the discarded pages go with them.
    """
    with store.edit(batch_id) as batch:
        scan = batch.scan
        if batch.status != BatchStatus.SCAN or scan is None:
            raise ValueError(M("scan.no_scan"))
        if scan.run.running:
            raise ValueError(M("scan.still_running"))
        if not scan.bundles:
            raise ValueError(M("scan.nothing_to_discard"))
        no = len(scan.bundles)
        latest = scan.bundles[-1]
        if what == "page":
            if not latest.flatbed or latest.front == 0:
                raise ValueError(M("scan.single_page_flatbed_only"))
            for kind in ("full", "thumb"):
                store.scan_image(batch_id, no, "front", latest.front, kind).unlink(missing_ok=True)
            scan.crops.pop(scan_key(no, "front", latest.front), None)
            latest.front -= 1
            if latest.front == 0:
                scan.bundles.pop()
        else:
            shutil.rmtree(store.scan_side_dir(batch_id, no, "back"), ignore_errors=True)
            removed = f"{no}/back/" if what == "back" else f"{no}/"
            scan.crops = {k: v for k, v in scan.crops.items() if not k.startswith(removed)}
            if what == "back":
                latest.back = 0
            else:
                shutil.rmtree(store.scan_side_dir(batch_id, no, "front"), ignore_errors=True)
                scan.bundles.pop()
        scan.run = ScanRun()


def scan_order[T](front: list[T], back: list[T], back_reversed: bool) -> list[T]:
    """Reading order of a bundle scanned on both sides: F1, B1, F2, B2, and so on.

    back_reversed=True is the normal case: the bundle was turned over as a whole, the back side of the last
    sheet came out of the feeder first.
    """
    if len(front) != len(back):
        raise pdf_ops.PageCountError(len(front), len(back))
    back_pages = back[::-1] if back_reversed else back
    return [page for pair in zip(front, back_pages, strict=True) for page in pair]


def scan_pages(batch: Batch) -> list[list[tuple[int, str, int]]]:
    """Per bundle the scanned pages as (bundle, side, page) in reading order.

    Bundles from the feeder are interleaved in mode "two_pass"; bundles from the flatbed are in order already.
    """
    result: list[list[tuple[int, str, int]]] = []
    for no, bundle in enumerate(batch.scan.bundles if batch.scan else [], start=1):
        if not bundle.front:
            continue
        pages = [(no, "front", n) for n in range(1, bundle.front + 1)]
        if batch.mode == "two_pass" and not bundle.flatbed:
            back = [(no, "back", n) for n in range(1, bundle.back + 1)]
            pages = scan_order(pages, back, batch.back_reversed)
        result.append(pages)
    return result


def _build_scan_pdfs(store: Store, batch: Batch) -> list[Path]:
    """One PDF per bundle in the input directory, the pages already in reading order."""
    input_dir = store.input_dir(batch.id)
    input_dir.mkdir(exist_ok=True)
    files: list[Path] = []
    for pages in scan_pages(batch):
        dest = input_dir / f"{pages[0][0]:03d}.pdf"
        pdf_ops.pdf_from_jpegs([store.scan_image(batch.id, *page) for page in pages], batch.scan.dpi, dest)
        files.append(dest)
    return files
