"""Dividing a batch into two batches."""

from __future__ import annotations

from datetime import timedelta

from ..messages import M
from ..models import REASON_BLANK, AiState, Batch, BatchStatus, Page, SortState, part_name
from ..store import Store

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
