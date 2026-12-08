"""Import of confirmed documents into Paperless."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime

from ..config import Settings
from ..imaging import pdf_ops
from ..messages import M, Text, message_from
from ..models import BatchStatus, DocStatus
from ..paperless import PaperlessClient, PaperlessError
from ..store import Store

log = logging.getLogger(__name__)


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
