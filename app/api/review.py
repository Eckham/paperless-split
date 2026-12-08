"""Review: save the review, run the AI split or sort again, undo a sort, divide a batch."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .. import jobs
from ..messages import M, current_language, message_from
from ..models import BatchStatus, ReviewInput, apply_review
from .context import Ctx
from .schemas import DivideInput, SortInput

router = APIRouter(prefix="/api")


@router.put("/batches/{batch_id}/review")
def save_review(ctx: Ctx, batch_id: str, payload: ReviewInput) -> dict[str, Any]:
    """Saves the user's review as the page list the interface keeps.

    Covers split points, rotation, deletion marks, titles, crops, deskewing, contrast and the
    AI-confirmed flag.
    """
    with ctx.store.edit(batch_id) as batch:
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
        return ctx.summary(batch)


@router.post("/batches/{batch_id}/analyze", status_code=202)
def start_analysis(ctx: Ctx, batch_id: str) -> dict[str, Any]:
    """Runs the AI split again, with reasons in the language of this request."""
    with ctx.store.edit(batch_id) as batch:
        if batch.status != BatchStatus.REVIEW:
            raise HTTPException(409, M("analysis.review_only"))
        batch.status = BatchStatus.ANALYZING
        batch.language = current_language.get()  # reasons in the language used for the new analysis
        batch.ai.error = ""
    ctx.worker.schedule_analysis(batch_id)
    return ctx.summary(ctx.store.load(batch_id))


@router.post("/batches/{batch_id}/sort", status_code=202)
def start_sort(ctx: Ctx, batch_id: str, payload: SortInput | None = None) -> dict[str, Any]:
    """AI sort: put the pages into reading order by content and turn them upright, then split again.

    With `from_page` and `to_page` only the pages in between; everything else in the batch stays as it is.
    """
    payload = payload or SortInput()
    try:
        jobs.begin_sort(ctx.store, batch_id, payload.from_page, payload.to_page, current_language.get())
    except ValueError as error:
        raise HTTPException(409, message_from(error)) from error
    ctx.worker.schedule_sort(batch_id)
    return ctx.summary(ctx.store.load(batch_id))


@router.post("/batches/{batch_id}/sort/undo")
def undo_sort(ctx: Ctx, batch_id: str) -> dict[str, Any]:
    """Restores the batch as it was before the last AI sort."""
    try:
        jobs.undo_sort(ctx.store, batch_id)
    except ValueError as error:
        raise HTTPException(409, message_from(error)) from error
    return ctx.details(batch_id)


@router.get("/batches/{batch_id}/divide")
def divide_preview(ctx: Ctx, batch_id: str, before_page: int) -> dict[str, Any]:
    """For the confirmation before dividing: how many pages stay and go, and what the new batch is called."""
    try:
        return jobs.divide_preview(ctx.store, batch_id, before_page)
    except ValueError as error:
        raise HTTPException(409, message_from(error)) from error


@router.post("/batches/{batch_id}/divide", status_code=201)
def divide(ctx: Ctx, batch_id: str, payload: DivideInput) -> dict[str, Any]:
    """Divides the batch before a page: the pages from there on become a batch of their own in review."""
    try:
        new = jobs.divide_batch(ctx.store, batch_id, payload.before_page)
    except ValueError as error:
        raise HTTPException(409, message_from(error)) from error
    return {"batch": ctx.details(batch_id), "doc_start": ctx.summary(new)}
