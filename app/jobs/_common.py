"""Types, constants and helpers shared by the jobs."""

from __future__ import annotations

from collections.abc import Callable

from ..ai.sorter import ArrangeFn, ReadFn
from ..ai.splitter import AskFn
from ..messages import Text
from ..models import BatchStatus, Progress
from ..paperless import PaperlessClient
from ..scanner import ScannerClient
from ..store import Store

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


# --- Helpers ---------------------------------------------------------------


def progress(store: Store, batch_id: str, step: str, done: int, total: int) -> None:
    """Records how far a step of a batch has got."""
    with store.edit(batch_id) as batch:
        batch.progress = Progress(step=step, done=done, total=total)


def set_error(store: Store, batch_id: str, message: Text) -> None:
    """Marks the batch as failed with this message."""
    with store.edit(batch_id) as batch:
        batch.status = BatchStatus.FAILED
        batch.error = message
        batch.progress = Progress()
