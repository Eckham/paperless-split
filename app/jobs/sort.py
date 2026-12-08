"""AI sort: bring pages into reading order and undo it again."""

from __future__ import annotations

import logging
from datetime import datetime

from .. import llm
from ..ai.sorter import READ_CONCURRENCY, SortResult, moved_pages, sheet_numbers, slot_in, sort_pages
from ..ai.splitter import AiError, Usage
from ..config import Settings
from ..imaging import pdf_ops
from ..llm import not_configured
from ..messages import M, Text, message_from
from ..models import AiState, Batch, BatchStatus, MovedPage, Progress, RotatedPage, SortState
from ..store import BatchMissing, Store
from ._common import STEP_SORT, AskerFactory, SorterFactory
from .analyze import analyze_batch

log = logging.getLogger(__name__)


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
    """Puts the pages into reading order with the AI and turns rotated pages upright (app/ai/sorter.py).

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
