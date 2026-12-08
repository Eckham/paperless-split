"""AI analysis: let the model propose split points and apply its verdicts."""

from __future__ import annotations

import logging
from datetime import datetime

from ..ai.splitter import AiError, Usage, analyze
from ..config import Settings
from ..imaging import pdf_ops
from ..llm import not_configured
from ..messages import M, Text, message_from
from ..models import REASON_SEPARATOR, TITLE_MAX, AiHint, AiState, Batch, BatchStatus, Progress
from ..store import Store
from ._common import STEP_AI, AskerFactory

log = logging.getLogger(__name__)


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
        reset_split(batch, page_range)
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
            apply_verdicts(batch, candidate_ids, verdicts, context)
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


def reset_split(batch: Batch, page_range: set[int] | None = None) -> None:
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


def apply_verdicts(batch: Batch, candidate_ids: list[int], verdicts: dict, from_index: int = 0) -> None:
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
