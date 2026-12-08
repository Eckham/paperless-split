"""Background work: scan batches, prepare them, AI analysis, import into Paperless, clean up.

Three threads: one for preparation and analysis (pdfium may only run in one thread), one for the import
(waits for Paperless and must not hold up new uploads), one for the scanner (one device, one pass at a
time). A fourth polls the inbox folder (app/inbox.py) if one is configured. The work steps themselves are
ordinary functions and can be tested without threads.
"""

from __future__ import annotations

import io
import logging
import os
import queue
import re
import shutil
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image

from . import contrast, llm, pdf_ops, skew
from .blank import crop_image, dark_share, is_blank
from .config import Settings
from .inbox import Inbox
from .llm import not_configured
from .messages import M, Text, message_from
from .models import (
    REASON_BLANK,
    REASON_SEPARATOR,
    TITLE_MAX,
    AiHint,
    AiState,
    Batch,
    BatchStatus,
    DocStatus,
    Faint,
    MovedPage,
    Page,
    Progress,
    RotatedPage,
    ScanRun,
    SortState,
    part_name,
    scan_key,
)
from .paperless import PaperlessClient, PaperlessError
from .scanner import (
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
from .sorter import (
    READ_CONCURRENCY,
    ArrangeFn,
    ReadFn,
    Sorter,
    SortResult,
    moved_pages,
    sheet_numbers,
    slot_in,
    sort_pages,
)
from .splitter import AiError, Asker, AskFn, Usage, analyze
from .store import BatchMissing, Store

log = logging.getLogger(__name__)

AskerFactory = Callable[[Callable[[int], bytes], str], AskFn]
# Builds the two requests of the AI sort; gets image_for(position, extra rotation) and, for batches from a
# duplex scanner, the sheet number per position (otherwise an empty dict)
SorterFactory = Callable[[Callable[[int, int], bytes], dict[int, int], str], tuple[ReadFn, ArrangeFn]]
PaperlessFactory = Callable[[], PaperlessClient]
ScannerFactory = Callable[[], ScannerClient]

# Ways a scan pass can end, in addition to those from scanner.py
OUTCOME_CANCELLED = "cancelled"
OUTCOME_LIMIT = "limit"
SCAN_THUMB_PX = 320

STEP_MERGE = "merging"
STEP_PREVIEW = "preview"
STEP_AI = "ai"
STEP_SORT = "sorting"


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


# --- Preparation -----------------------------------------------------------


def prepare(store: Store, settings: Settings, batch_id: str) -> None:
    """Merges the uploaded files, creates preview images and marks blank pages."""
    try:
        _prepare(store, settings, batch_id)
    except BatchMissing:
        raise
    except pdf_ops.PdfInputError as error:
        _set_error(store, batch_id, message_from(error))
    except Exception:
        log.exception("Preparation of batch %s failed", batch_id)
        _set_error(store, batch_id, M("preparation.unexpected"))


def _prepare(store: Store, settings: Settings, batch_id: str) -> None:
    batch = store.load(batch_id)
    merged = store.merged(batch_id)
    input_dir = store.input_dir(batch_id)

    if not merged.exists():
        _progress(store, batch_id, STEP_MERGE, 0, 0)
        temp = merged.with_name("merged.tmp.pdf")
        if batch.source == "scanner":
            # Front and back sides are already interleaved per bundle
            pdf_ops.concatenate(_build_scan_pdfs(store, batch), temp)
        else:
            files = sorted(input_dir.iterdir())
            if batch.mode == "two_pass":
                pdf_ops.merge(files[0], files[1], temp, batch.back_reversed)
            else:
                pdf_ops.concatenate(files, temp)
        os.replace(temp, merged)
    shutil.rmtree(input_dir, ignore_errors=True)
    shutil.rmtree(store.scan_dir(batch_id), ignore_errors=True)

    total = pdf_ops.page_count(merged)
    pages: list[Page] = []
    # Crops from the scan view: page n of the merged PDF is the n-th scanned page
    crops: dict[int, list[float]] = {}
    if batch.source == "scanner" and batch.scan:
        order = [page for bundle in scan_pages(batch) for page in bundle]
        for number, place in enumerate(order, start=1):
            crop = batch.scan.crops.get(scan_key(*place))
            if crop:
                crops[number] = crop

    # Contrast can only be raised on scanned images: measuring is only worthwhile there
    scans = pdf_ops.contrast_pages(merged) if settings.contrast else set()

    def per_page(number: int, image: Image.Image) -> None:
        faint = contrast.measure(image, settings.contrast_min) if number in scans else None
        # Measure blank pages and skew on the enhanced image: faint print would otherwise count as blank.
        # The stored preview image stays as it is; the interface raises the contrast itself.
        clear_image = contrast.apply(image, contrast.levels(faint, "white"))
        # Blank is what is blank within the crop: a till receipt on white A4 is not a blank page
        ratio = dark_share(crop_image(clear_image, crops.get(number)))
        empty = is_blank(ratio, settings.blank_threshold)
        if empty:
            faint = None  # only the noise of the paper was stretched
        angle = 0.0
        if settings.deskew and not empty:
            angle = skew.correction(clear_image, settings.deskew_min, settings.deskew_max)
        large, thumb = store.image(batch_id, number, "large"), store.image(batch_id, number, "thumb")
        if angle:
            # The preview shows the deskewed page; the unrotated one stays next to it for "Deskewing off"
            pdf_ops.save_preview(
                image, store.image(batch_id, number, "large_raw"), store.image(batch_id, number, "thumb_raw")
            )
            pdf_ops.save_preview(pdf_ops.rotate_preview(image, angle), large, thumb)
        else:
            pdf_ops.save_preview(image, large, thumb)
        pages.append(
            Page(
                id=number,
                removed=empty,
                removed_reason=REASON_BLANK if empty else "",
                doc_start=number == 1,
                dark_ratio=round(ratio, 5),
                crop=crops.get(number),
                skew=angle,
                faint=Faint(black=faint.black, paper=faint.paper, white=faint.white) if faint else None,
            )
        )
        _progress(store, batch_id, STEP_PREVIEW, number, total)

    pdf_ops.render_pages(merged, per_page)

    with store.edit(batch_id) as batch:
        batch.pages = pages
        batch.blank_detected = sum(1 for s in pages if s.removed)
        batch.status = BatchStatus.ANALYZING
        batch.progress = Progress(step=STEP_AI)


# --- AI analysis -----------------------------------------------------------


def analyze_batch(store: Store, settings: Settings, batch_id: str, asker_factory: AskerFactory) -> None:
    """Lets the AI suggest split points. If it fails, the batch can still be reviewed without suggestions.

    After sorting a range (batch.sort.analysis_pending) the AI only judges its pages: outside it, split
    points, titles and AI hints stay as they are, and so does the state of the last full analysis (batch.ai).
    The AI also sees the page before the range, so that it can tell whether the first page of the range
    continues a document; its verdict on that page is discarded. Costs and errors are then recorded on the
    sort (cost_usd, split_error).
    """
    with store.edit(batch_id) as batch:
        state = batch.sort
        page_range = set(state.page_range) if state and state.analysis_pending else set()
        _reset(batch, page_range)
        batch.status = BatchStatus.ANALYZING
        candidates = [s for s in batch.pages if not s.removed]
        context = 0  # this many candidates at the beginning only serve as context
        sort_cost = 0.0
        if page_range:
            first = next((i for i, s in enumerate(candidates) if s.id in page_range), len(candidates))
            inside = [s for s in candidates if s.id in page_range]
            context = 1 if first > 0 and inside else 0
            candidates = candidates[first - context : first] + inside
            sort_cost = state.cost_usd
            state.split_error = ""
        else:
            batch.ai = AiState(provider=settings.ai_provider, model=settings.model)
        batch.progress = Progress(step=STEP_AI, total=len(candidates))
        language = batch.language
    candidate_ids = [s.id for s in candidates]
    rotations = {s.id: s.rotation for s in candidates}
    crops = {s.id: s.crop for s in candidates}
    # The AI sees the page as the review shows it: deskewed, unless the user has switched that off
    kinds = {s.id: "large_raw" if s.skew and not s.deskew else "large" for s in candidates}
    stretches = {s.id: s.stretch() for s in candidates}  # faint pages with raised contrast

    def image_for(position: int) -> bytes:
        page = candidate_ids[position]
        return pdf_ops.ai_image(
            store.image(batch_id, page, kinds[page]),
            settings.image_px,
            rotations[page],
            crops[page],
            stretches[page],
        )

    answered = False  # the AI answered at least one window

    def after_window(done: int, usage: Usage) -> bool:
        nonlocal answered
        answered = True
        costs = settings.cost_usd(usage.input, usage.output)
        with store.edit(batch_id) as batch:
            batch.progress.done = done
            if page_range:
                batch.sort.cost_usd = round(sort_cost + costs, 4)
            else:
                batch.ai.input_tokens = usage.input
                batch.ai.output_tokens = usage.output
                batch.ai.cost_usd = round(costs, 4)
        return costs < settings.cost_limit_usd

    error: Text = ""
    verdicts = {}
    try:
        if not candidate_ids:
            pass
        elif not settings.ai_ready:
            raise AiError(not_configured(settings))
        else:
            verdicts, _ = analyze(
                len(candidate_ids),
                asker_factory(image_for, language),
                settings.window,
                settings.overlap,
                after_window,
            )
    except AiError as ai_error:
        error = message_from(ai_error)
    except Exception:
        log.exception("AI analysis of batch %s failed", batch_id)
        error = M("ai.unexpected_analysis")

    with store.edit(batch_id) as batch:
        if not error:
            _apply_verdicts(batch, candidate_ids, verdicts, context)
        # After a range the suggestion is the state of now: outside it, what applied before the sort
        batch.suggestion = [s.model_copy(deep=True) for s in batch.pages]
        if page_range:
            batch.sort.analysis_pending = False
            batch.sort.split_error = error
            costs = round(batch.sort.cost_usd - sort_cost, 4)
        else:
            batch.ai.error = error
            batch.ai.finished = not error
            costs = batch.ai.cost_usd
        batch.status = BatchStatus.REVIEW
        batch.progress = Progress()
        pages = len(candidate_ids) - context
    # A model without a price still counts as an analysis in the ledger
    if costs > 0 or (answered and settings.ai_free):
        store.record_cost(datetime.now().strftime("%Y-%m"), costs, pages)


def _reset(batch: Batch, page_range: set[int] | None = None) -> None:
    """Removes all split points and AI hints.

    Rotation, order and deletion marks stay, only separator sheets detected by the AI are judged again.
    With `page_range` this only applies to its pages.
    """
    for i, page in enumerate(batch.pages):
        if page_range and page.id not in page_range:
            continue
        page.doc_start = i == 0
        page.title = ""
        page.excluded = False
        page.ai = None
        if page.removed and page.removed_reason == REASON_SEPARATOR:
            page.removed = False
            page.removed_reason = ""


def _apply_verdicts(batch: Batch, candidate_ids: list[int], verdicts: dict, from_index: int = 0) -> None:
    """Applies the verdicts to the pages. The first `from_index` candidates were only context and stay as they are."""
    by_id = {s.id: s for s in batch.pages}
    pending = None  # boundary the AI attached to a separator sheet: applies to the next page with content
    for position in sorted(verdicts):
        if position < from_index:
            continue
        verdict = verdicts[position]
        page = by_id[candidate_ids[position]]
        if verdict.blank_or_separator:
            page.removed = True
            page.removed_reason = REASON_SEPARATOR
            if verdict.starts_new_document and position > 0:
                pending = verdict
            continue
        source = verdict if verdict.starts_new_document or pending is None else pending
        starts = verdict.starts_new_document or pending is not None
        pending = None
        page.doc_start = starts or page.doc_start
        if position > 0:
            page.ai = AiHint(confidence=source.confidence, reason=source.reason.strip()[:200])
        if starts:
            page.title = (verdict.title or source.title).strip()[:TITLE_MAX]


# --- AI sort ---------------------------------------------------------------


def range_of(batch: Batch, from_page: int | None, to_page: int | None) -> list[int]:
    """The pages (Page.id) from `from_page` to `to_page` in the current order, both inclusive.

    Without values, or if the range covers all pages: an empty list, meaning the whole batch. Raises
    ValueError with a message for the user.
    """
    if from_page is None and to_page is None:
        return []
    ids = [s.id for s in batch.pages]
    if from_page not in ids or to_page not in ids:
        raise ValueError(M("sort.range_mismatch"))
    first, last = sorted((ids.index(from_page), ids.index(to_page)))
    if first == 0 and last == len(ids) - 1:
        return []
    if sum(1 for s in batch.pages[first : last + 1] if not s.removed) < 2:
        raise ValueError(M("sort.range_too_small"))
    return ids[first : last + 1]


def begin_sort(
    store: Store, batch_id: str, from_page: int | None = None, to_page: int | None = None, language: str | None = None
) -> None:
    """Saves the current state (for "Undo sorting") and sends the batch into the sort.

    With `from_page` and `to_page` (Page.id) only the pages in between are sorted. The caller schedules the
    job afterwards. Raises ValueError with a message for the user. `language`: language of the reasons from now on.
    """
    with store.edit(batch_id) as batch:
        if batch.status != BatchStatus.REVIEW:
            raise ValueError(M("sort.review_only"))
        if language:
            batch.language = language
        batch.sort = SortState(
            running=True,
            page_range=range_of(batch, from_page, to_page),
            before=[s.model_copy(deep=True) for s in batch.pages],
            before_suggestion=[s.model_copy(deep=True) for s in batch.suggestion],
            before_ai=batch.ai.model_copy(deep=True),
        )
        batch.status = BatchStatus.ANALYZING
        batch.progress = Progress(step=STEP_SORT)


def sort_batch(
    store: Store, settings: Settings, batch_id: str, sorter_factory: SorterFactory, asker_factory: AskerFactory
) -> None:
    """Puts the pages into reading order with the AI and turns rotated pages upright (app/sorter.py).

    If something changed, the AI then suggests the split points again on the new order. If the sort fails
    or changes nothing, the batch goes back into review as it was. The state before was saved by the call
    that scheduled the sort (batch.sort.before).

    Sections that recognisably lie backward (bundle put into the feeder the wrong way round) are reversed by
    the service itself before the AI determines the order in detail (sorter.backward_sections).

    If a range is selected (batch.sort.page_range), the AI reads, orders and rotates only its pages. They stay
    in the slots of the range; nothing changes before or behind it, and only the range is split again.
    """
    with store.edit(batch_id) as batch:
        if batch.status != BatchStatus.ANALYZING or batch.sort is None or not batch.sort.running:
            return
        page_range = set(batch.sort.page_range)
        # The AI does not see deleted pages (blank pages, separator sheets, manual): they stay behind their page
        candidates = [s for s in batch.pages if not s.removed and (not page_range or s.id in page_range)]
        batch.progress = Progress(step=STEP_SORT, total=len(candidates))
        language = batch.language
    ids = [s.id for s in candidates]
    rotations = {s.id: s.rotation for s in candidates}
    crops = {s.id: s.crop for s in candidates}
    kinds = {s.id: "large_raw" if s.skew and not s.deskew else "large" for s in candidates}
    stretches = {s.id: s.stretch() for s in candidates}
    # Only a document scanner reads both sides of a sheet in one pass: there, pages 2n-1 and 2n of the file are
    # one sheet. With two passes the pair depends on the interleaving and may itself be the mistake.
    sheets = sheet_numbers(ids) if batch.source == "inbox" else {}

    def image_for(position: int, extra: int = 0) -> bytes:
        page = ids[position]
        return pdf_ops.ai_image(
            store.image(batch_id, page, kinds[page]),
            settings.image_px,
            (rotations[page] + extra) % 360,
            crops[page],
            stretches[page],
        )

    costs = 0.0
    answered = False  # the AI answered at least one window

    def after_window(read_count: int, usage: Usage) -> bool:
        nonlocal costs, answered
        answered = True
        costs = settings.cost_usd(usage.input, usage.output)
        with store.edit(batch_id) as batch:
            batch.progress.done = read_count
            batch.sort.cost_usd = round(costs, 4)
        return costs < settings.cost_limit_usd

    error: Text = ""
    result = SortResult(order=list(range(len(ids))))
    try:
        if len(ids) < 2:
            pass  # nothing to order
        elif not settings.ai_ready:
            raise AiError(not_configured(settings))
        else:
            read, arrange = sorter_factory(image_for, sheets, language)
            side_by_side = min(READ_CONCURRENCY, llm.concurrency(settings))
            result = sort_pages(len(ids), read, arrange, settings.window, after_window, side_by_side, sheets)
            costs = settings.cost_usd(result.usage.input, result.usage.output)
            if result.backward:
                sections = ", ".join(f"{ids[first]}–{ids[last]}" for first, last in result.backward)
                log.info("AI sort of batch %s: reversed sections lying backward (%s)", batch_id, sections)
    except AiError as ai_error:
        error = message_from(ai_error)
    except BatchMissing:
        raise  # deleted during the sort
    except Exception:
        log.exception("AI sort of batch %s failed", batch_id)
        error = M("ai.unexpected_sort")

    changed = False
    with store.edit(batch_id) as batch:
        state = batch.sort
        state.running = False
        state.cost_usd = round(costs, 4)
        state.error = error
        if not error:
            new = [ids[position] for position in result.order]
            reason = {ids[position]: text for position, text in result.reasons.items()}
            # With a swap it is open which of the two pages "moved": the one the AI named
            relocated = moved_pages(ids, new, preferred=reason)
            state.moved = [MovedPage(id=i, reason=reason.get(i, "")) for i in new if i in relocated]
            state.rotated = [
                RotatedPage(id=ids[position], degrees=degrees) for position, degrees in sorted(result.rotations.items())
            ]
            changed = bool(relocated or result.rotations)
            state.unchanged = not changed
        if changed:
            by_id = {s.id: s for s in batch.pages}
            for position, degrees in result.rotations.items():
                page = by_id[ids[position]]
                page.rotation = (page.rotation + degrees) % 360
            all_ids = [s.id for s in batch.pages]
            first, end = 0, len(all_ids)
            if page_range:
                slots = [slot for slot, page in enumerate(all_ids) if page in page_range]
                first, end = slots[0], slots[-1] + 1
            batch.pages = [by_id[i] for i in all_ids[:first] + slot_in(all_ids[first:end], new) + all_ids[end:]]
            # After a restart in the middle, the analysis again judges only the range
            state.analysis_pending = bool(page_range)
        else:
            # The state before is the current one: there is nothing to undo and nothing to split again
            state.before, state.before_suggestion, state.before_ai = [], [], None
            batch.status = BatchStatus.REVIEW
            batch.progress = Progress()
    if costs > 0 or (answered and settings.ai_free):
        store.record_cost(datetime.now().strftime("%Y-%m"), costs, len(ids))
    if changed:
        analyze_batch(store, settings, batch_id, asker_factory)


def undo_sort(store: Store, batch_id: str) -> None:
    """Restores the state before the AI sort: order, rotations, split points, titles.

    What the sort and the analysis after it have cost stays recorded on the batch. Raises ValueError with a
    message for the user if there is nothing to undo.
    """
    with store.edit(batch_id) as batch:
        state = batch.sort
        if batch.status != BatchStatus.REVIEW:
            raise ValueError(M("sort.undo_review_only"))
        if state is None or not state.before:
            raise ValueError(M("sort.nothing_to_undo"))
        if {s.id for s in state.before} != {s.id for s in batch.pages}:
            raise ValueError(M("sort.snapshot_mismatch"))
        # The sort and the analysis after it. For a range both are already recorded on the sort.
        costs = state.cost_usd + (0.0 if state.page_range else batch.ai.cost_usd)
        batch.pages = state.before
        batch.suggestion = state.before_suggestion
        batch.ai = state.before_ai or AiState()
        batch.sort = SortState(cost_usd=round(costs, 4))


# --- Dividing a batch ------------------------------------------------------


def _divide_index(batch: Batch, before_page: int) -> int:
    """Index of the page `before_page` in the batch, where it is divided. Raises ValueError with a user message."""
    if batch.status != BatchStatus.REVIEW:
        raise ValueError(M("divide.review_only"))
    ids = [s.id for s in batch.pages]
    if before_page not in ids:
        raise ValueError(M("divide.foreign_page"))
    if ids[0] == before_page:
        raise ValueError(M("divide.first_page"))
    return ids.index(before_page)


def divide_preview(store: Store, batch_id: str, before_page: int) -> dict[str, int | str]:
    """What dividing before the page `before_page` would yield, for the confirmation: page counts and the new name."""
    batch = store.load(batch_id)
    spot = _divide_index(batch, before_page)
    return {
        "name": part_name(batch.name, {s.name for s in store.all()}),
        "staying": spot,
        "moving": len(batch.pages) - spot,
    }


def divide_batch(store: Store, batch_id: str, before_page: int) -> Batch:
    """Divides a batch in review before the page `before_page` (Page.id) and returns the new batch.

    The pages before it stay in the batch, the pages from `before_page` on become a batch of their own in
    review, with their split points, titles, rotations, crops and deletion marks. The pages keep their numbers;
    both batches share merged.pdf (app/store.py, branch_off). An AI sort cannot be undone in either of them
    afterwards: its saved state covers all pages. What the AI has cost so far stays recorded on the old batch.
    Dividing cannot be undone. Raises ValueError with a message for the user.
    """
    taken = {s.name for s in store.all()}
    with store.edit(batch_id) as batch:
        spot = _divide_index(batch, before_page)
        front, back = batch.pages[:spot], batch.pages[spot:]
        back_ids = {s.id for s in back}

        def ratio(pages: list[Page], rear: bool) -> list[Page]:
            """The pages of one part. The first one starts a document, even if the division is in the middle of one."""
            part_pages = [s.model_copy(deep=True) for s in pages if (s.id in back_ids) == rear]
            if part_pages:
                part_pages[0].doc_start = True
            return part_pages

        new = Batch(
            id=store.new_id(),
            name=part_name(batch.name, taken),
            mode=batch.mode,
            back_reversed=batch.back_reversed,
            source=batch.source,
            source_file=batch.source_file,
            # A tiny bit older: in the overview (newest first) the part appears directly below its origin
            created=batch.created - timedelta(microseconds=1),
            status=BatchStatus.REVIEW,
            source_pages=list(batch.source_pages),
            blank_detected=sum(1 for s in back if s.removed and s.removed_reason == REASON_BLANK),
            pages=ratio(back, True),
            suggestion=ratio(batch.suggestion, True),
            ai=AiState(model=batch.ai.model, error=batch.ai.error, finished=batch.ai.finished),
            tag_mode=batch.tag_mode,
            language=batch.language,
        )
        store.branch_off(batch_id, new, sorted(back_ids))
        batch.pages = front
        batch.suggestion = ratio(batch.suggestion, False)
        batch.blank_detected = sum(1 for s in front if s.removed and s.removed_reason == REASON_BLANK)
        if batch.sort is not None:
            batch.sort = SortState(cost_usd=batch.sort.cost_usd)
    # Only now that both states are saved: if it aborts before, the old batch still has everything
    store.remove_images(batch_id, back_ids)
    return new


# --- Import into Paperless -------------------------------------------------


def import_batch(
    store: Store,
    settings: Settings,
    batch_id: str,
    paperless: PaperlessClient,
    wait_for: Callable[[float], None] = time.sleep,
    interval_s: float = 3.0,
    timeout_s: float = 1800.0,
) -> None:
    """Uploads all waiting documents and follows the processing in Paperless to the end."""
    batch = store.load(batch_id)
    if batch.status != BatchStatus.IMPORTING:
        return

    tag_name = {"manual": settings.tag_manual, "auto": settings.tag_auto, "none": ""}[batch.tag_mode]  # may be empty
    waiting = [d.no for d in batch.documents if d.status == DocStatus.WAITING]
    tags: list[int] = []
    try:
        if tag_name and waiting:
            tags = paperless.tag_ids([tag_name])
    except PaperlessError as error:
        # Upload nothing, but keep following documents that are already running
        with store.edit(batch_id) as batch:
            for doc in batch.documents:
                if doc.status == DocStatus.WAITING:
                    doc.status, doc.message = DocStatus.FAILED, message_from(error)
        waiting = []

    merged = store.merged(batch_id)
    for no in waiting:
        # Creating and uploading run without the batch lock (uploading may take minutes). Nobody can change the
        # document in the meantime: it is "waiting", so deleting and "Try again" are refused.
        batch = store.load(batch_id)
        doc = next(d for d in batch.documents if d.no == no)
        file = store.document(batch_id, no)
        task_id, status, message = "", DocStatus.RUNNING, ""
        try:
            # Create the file only once: on a second attempt Paperless recognises the same content as a duplicate
            if not file.exists():
                crops = doc.crops or [None] * len(doc.pages)
                deskews = doc.deskews or [0.0] * len(doc.pages)
                contrasts = doc.contrasts or [None] * len(doc.pages)
                pdf_ops.create_document(
                    merged,
                    list(zip(doc.pages, doc.rotations, crops, deskews, contrasts, strict=True)),
                    file,
                )
            title = doc.title or str(M("import.default_title", name=batch.name, no=no))
            task_id = paperless.upload_pdf(file, title, tags, _filename(batch.name, no))
        except PaperlessError as error:
            status, message = DocStatus.FAILED, message_from(error)
        except Exception:
            # For example a PDF that cannot be created: only this document fails, visibly for the user.
            # The others continue, and the batch does not hang in the import without a message.
            log.exception("Document %s of batch %s could not be imported", no, batch_id)
            file.unlink(missing_ok=True)  # recreate on the next attempt
            status = DocStatus.FAILED
            message = M("import.unexpected")
        with store.edit(batch_id) as batch:
            doc = next(d for d in batch.documents if d.no == no)
            doc.task_id, doc.status, doc.message = task_id, status, message

    begin = time.monotonic()
    first_round = True
    while True:
        ongoing = [d.no for d in store.load(batch_id).documents if d.status == DocStatus.RUNNING]
        if not ongoing:
            break
        if not first_round:
            wait_for(interval_s)
        first_round = False
        # After the deadline, whatever Paperless reports now counts: unfinished becomes an error, the loop ends
        expired = time.monotonic() - begin > timeout_s
        for no in ongoing:
            _check_task(store, settings, batch_id, no, paperless, expired)

    with store.edit(batch_id) as batch:
        if all(d.status in (DocStatus.IMPORTED, DocStatus.DUPLICATE) for d in batch.documents):
            batch.status = BatchStatus.IMPORTED
            batch.imported_at = datetime.now().astimezone()


def _check_task(
    store: Store, settings: Settings, batch_id: str, no: int, paperless: PaperlessClient, expired: bool
) -> None:
    """Asks Paperless for the state of a running document and records the result.

    Paperless is asked without the batch lock; the result is only recorded if the document is still
    following the same task at that time.
    """
    batch = store.load(batch_id)
    doc = next(d for d in batch.documents if d.no == no)
    task_id = doc.task_id
    message: Text = ""
    try:
        state = paperless.task(task_id)
    except PaperlessError as error:
        if not expired:
            return
        state, message = None, message_from(error)
    if state is not None and state.success and settings.note_enabled and state.document_id:
        try:
            paperless.note(state.document_id, f"{M('import.note_label')}: {batch.name}")
        except PaperlessError as error:
            message = M("import.note_missing", error=message_from(error))

    with store.edit(batch_id) as batch:
        doc = next(d for d in batch.documents if d.no == no)
        if doc.status != DocStatus.RUNNING or doc.task_id != task_id:
            return
        if state is None:
            doc.status, doc.message = DocStatus.FAILED, message  # Paperless unreachable, deadline passed
        elif not state.complete:
            if expired:
                doc.status = DocStatus.FAILED
                doc.message = M("import.not_in_time")
        elif state.success:
            doc.status, doc.paperless_id, doc.message = DocStatus.IMPORTED, state.document_id, message
        elif state.duplicate:
            doc.status, doc.paperless_id = DocStatus.DUPLICATE, state.duplicate_of
            doc.message = M("import.duplicate")
        else:
            # Paperless has aborted the processing for good, no document was created. Without a task ID
            # "Try again" uploads anew; with it only the same error message would come back. The file
            # is recreated then: if the error was caused by it, it would otherwise recur on every attempt.
            doc.status, doc.message = DocStatus.FAILED, M("import.paperless_says", message=state.message[:300])
            doc.task_id = ""
            store.document(batch_id, no).unlink(missing_ok=True)


def retry_document(store: Store, batch_id: str, no: int) -> None:
    """Resets a failed document. With a task ID the state is checked first, otherwise it is uploaded again.

    A task ID is only kept as long as Paperless had not finished yet (timeout).
    """
    with store.edit(batch_id) as batch:
        doc = next((d for d in batch.documents if d.no == no), None)
        if doc is None or doc.status != DocStatus.FAILED:
            raise ValueError(M("import.not_retryable"))
        doc.message = ""
        doc.status = DocStatus.RUNNING if doc.task_id else DocStatus.WAITING
        batch.status = BatchStatus.IMPORTING


FILE_PREFIX = "PaperlessSplit - "


def _filename(batch_name: str, no: int) -> str:
    """File name of the upload. A Paperless workflow can recognise the documents by the prefix."""
    clean = re.sub(r"[^\w .-]+", "_", batch_name, flags=re.UNICODE).strip(" ._") or "Batch"
    return f"{FILE_PREFIX}{clean[:80]} - {no:03d}.pdf"


# --- Cleaning up -----------------------------------------------------------


def clean_up(store: Store, settings: Settings, now: datetime | None = None, immediately: bool = False) -> int:
    """Deletes imported batches after the retention period (or all imported ones if immediately=True)."""
    now = now or datetime.now().astimezone()
    limit = now - timedelta(days=settings.retention_days)
    deleted = 0
    for batch in store.all():
        if batch.status != BatchStatus.IMPORTED or batch.imported_at is None:
            continue
        if immediately or batch.imported_at < limit:
            try:
                store.delete(batch.id)
                deleted += 1
            except BatchMissing:
                continue
    return deleted


# --- Helpers ---------------------------------------------------------------


def _progress(store: Store, batch_id: str, step: str, done: int, total: int) -> None:
    with store.edit(batch_id) as batch:
        batch.progress = Progress(step=step, done=done, total=total)


def _set_error(store: Store, batch_id: str, message: Text) -> None:
    with store.edit(batch_id) as batch:
        batch.status = BatchStatus.FAILED
        batch.error = message
        batch.progress = Progress()


# --- Threads ---------------------------------------------------------------


class Worker:
    """Accepts jobs and works them off in three background threads.

    A fourth thread watches the inbox folder if one is configured.
    """

    CLEANUP_INTERVAL_S = 3600.0
    INBOX_INTERVAL_S = 5.0

    def __init__(
        self,
        settings: Settings,
        store: Store,
        asker_factory: AskerFactory | None = None,
        sorter_factory: SorterFactory | None = None,
        paperless_factory: PaperlessFactory | None = None,
        scanner_factory: ScannerFactory | None = None,
        inbox: Inbox | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self._inbox = inbox
        self._asker_factory = asker_factory or self._default_asker
        self._sorter_factory = sorter_factory or self._default_sorter
        self._paperless_factory = paperless_factory or (
            lambda: PaperlessClient(settings.paperless_base_url, settings.paperless_api_token)
        )
        self._analysis: queue.Queue[tuple[str, str]] = queue.Queue()
        self._scanner_factory = scanner_factory or (lambda: ScannerClient(settings.scanner_url))
        self._importing: queue.Queue[str] = queue.Queue()
        self._scan: queue.Queue[str] = queue.Queue()
        self._scan_batch: str | None = None  # batch the scanner is currently running or scheduled for
        self._scan_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def _default_asker(self, image_for: Callable[[int], bytes], language: str) -> AskFn:
        prompt = self.settings.prompt("split_prompt", language)
        return Asker(llm.create(self.settings), self.settings.effort, prompt, image_for, language)

    def _default_sorter(
        self, image_for: Callable[[int, int], bytes], sheets: dict[int, int], language: str
    ) -> tuple[ReadFn, ArrangeFn]:
        sorter = Sorter(
            llm.create(self.settings),
            self.settings.effort,
            self.settings.prompt("sort_profile_prompt", language),
            self.settings.prompt("sort_order_prompt", language),
            image_for,
            sheets=sheets,
            language=language,
        )
        return sorter.read, sorter.arrange

    def start(self) -> None:
        """Starts the threads and resumes batches that were in progress at the last stop."""
        for batch in self.store.all():
            if batch.status == BatchStatus.SCAN and batch.scan and batch.scan.run.running:
                # The job at the device no longer exists after a restart: the user continues scanning
                with self.store.edit(batch.id) as s:
                    s.scan.run.running = s.scan.run.cancel = False
                    s.scan.run.outcome = OUTCOME_CANCELLED
                    s.scan.run.message = M("scan.restarted")
            if batch.status == BatchStatus.PREPARING:
                self.schedule_preparation(batch.id)
            elif batch.status == BatchStatus.ANALYZING:
                # An interrupted sort starts over; the state before is already saved
                if batch.sort and batch.sort.running:
                    self.schedule_sort(batch.id)
                else:
                    self.schedule_analysis(batch.id)
            elif batch.status == BatchStatus.IMPORTING and any(
                d.status in (DocStatus.WAITING, DocStatus.RUNNING) for d in batch.documents
            ):
                self.schedule_import(batch.id)
        runs = [(self._run_analysis, "analysis"), (self._run_import, "import"), (self._run_scan, "scan")]
        if self._inbox is not None:
            runs.append((self._run_inbox, "inbox"))
        for dest, name in runs:
            thread = threading.Thread(target=dest, name=f"arbeiter-{name}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        """Asks the background threads to stop; they finish the step they are working on."""
        self._stop.set()

    def schedule_preparation(self, batch_id: str) -> None:
        """Schedules preparing a new batch (merging the uploads, preview images, blank pages), then the AI split."""
        self._analysis.put(("preparation", batch_id))

    def schedule_analysis(self, batch_id: str) -> None:
        """Schedules the AI split of a batch."""
        self._analysis.put(("analysis", batch_id))

    def schedule_sort(self, batch_id: str) -> None:
        """AI sort, then the analysis. Runs in the analysis thread, so never next to another analysis."""
        self._analysis.put(("sort", batch_id))

    def schedule_import(self, batch_id: str) -> None:
        """Schedules the import of a confirmed batch into Paperless."""
        self._importing.put(batch_id)

    def schedule_scan(self, batch_id: str) -> bool:
        """Schedules a scan pass. False if the scanner is already working for a batch."""
        with self._scan_lock:
            if self._scan_batch is not None:
                return False
            self._scan_batch = batch_id
        self._scan.put(batch_id)
        return True

    def scan_batch(self) -> str | None:
        """ID of the batch the scanner is currently running for."""
        return self._scan_batch

    def scanner(self) -> ScannerClient:
        """New client for a query (state, capabilities). The caller closes it."""
        return self._scanner_factory()

    def _run_scan(self) -> None:
        while not self._stop.is_set():
            try:
                batch_id = self._scan.get(timeout=5.0)
            except queue.Empty:
                continue
            scanner = self._scanner_factory()
            try:
                scan_side(self.store, self.settings, scanner, batch_id)
            except BatchMissing:
                log.info("Batch %s was deleted while scanning", batch_id)
            except Exception:
                log.exception("Scan for batch %s failed", batch_id)
            finally:
                scanner.close()
                with self._scan_lock:
                    self._scan_batch = None

    def _run_inbox(self) -> None:
        """Polls the inbox folder and sends new batches into the preparation."""
        while not self._stop.wait(self.INBOX_INTERVAL_S):
            try:
                for batch_id in self._inbox.check():
                    self.schedule_preparation(batch_id)
            except Exception:
                log.exception("Checking the inbox folder failed")

    def _run_analysis(self) -> None:
        next_cleanup = 0.0
        while not self._stop.is_set():
            if time.monotonic() >= next_cleanup:
                next_cleanup = time.monotonic() + self.CLEANUP_INTERVAL_S
                try:
                    count = clean_up(self.store, self.settings)
                    if count:
                        log.info("Deleted %s imported batches after the retention period", count)
                except Exception:
                    log.exception("Clean-up failed")
            try:
                kind, batch_id = self._analysis.get(timeout=5.0)
            except queue.Empty:
                continue
            try:
                if kind == "sort":
                    sort_batch(self.store, self.settings, batch_id, self._sorter_factory, self._asker_factory)
                    continue
                if kind == "preparation":
                    prepare(self.store, self.settings, batch_id)
                    if self.store.load(batch_id).status != BatchStatus.ANALYZING:
                        continue
                analyze_batch(self.store, self.settings, batch_id, self._asker_factory)
            except BatchMissing:
                log.info("Batch %s was deleted while processing", batch_id)
            except Exception:
                log.exception("Job %s for batch %s failed", kind, batch_id)

    def _run_import(self) -> None:
        while not self._stop.is_set():
            try:
                batch_id = self._importing.get(timeout=5.0)
            except queue.Empty:
                continue
            paperless = self._paperless_factory()
            try:
                import_batch(self.store, self.settings, batch_id, paperless)
            except BatchMissing:
                log.info("Batch %s was deleted during the import", batch_id)
            except Exception:
                log.exception("Import of batch %s failed", batch_id)
            finally:
                paperless.close()
