"""Preparation: merge the scans or the upload into one PDF and render the previews."""

from __future__ import annotations

import logging
import os
import shutil

from PIL import Image

from ..config import Settings
from ..imaging import contrast, pdf_ops, skew
from ..imaging.blank import crop_image, dark_share, is_blank
from ..messages import M, message_from
from ..models import REASON_BLANK, BatchStatus, Faint, Page, Progress, scan_key
from ..store import BatchMissing, Store
from ._common import STEP_AI, STEP_MERGE, STEP_PREVIEW, progress, set_error
from .scan import _build_scan_pdfs, scan_pages

log = logging.getLogger(__name__)


# --- Preparation -----------------------------------------------------------


def prepare(store: Store, settings: Settings, batch_id: str) -> None:
    """Merges the uploaded files, creates preview images and marks blank pages."""
    try:
        _prepare(store, settings, batch_id)
    except BatchMissing:
        raise
    except pdf_ops.PdfInputError as error:
        set_error(store, batch_id, message_from(error))
    except Exception:
        log.exception("Preparation of batch %s failed", batch_id)
        set_error(store, batch_id, M("preparation.unexpected"))


def _prepare(store: Store, settings: Settings, batch_id: str) -> None:
    batch = store.load(batch_id)
    merged = store.merged(batch_id)
    input_dir = store.input_dir(batch_id)

    if not merged.exists():
        progress(store, batch_id, STEP_MERGE, 0, 0)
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
        progress(store, batch_id, STEP_PREVIEW, number, total)

    pdf_ops.render_pages(merged, per_page)

    with store.edit(batch_id) as batch:
        batch.pages = pages
        batch.blank_detected = sum(1 for s in pages if s.removed)
        batch.status = BatchStatus.ANALYZING
        batch.progress = Progress(step=STEP_AI)
