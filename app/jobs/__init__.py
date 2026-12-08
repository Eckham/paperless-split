"""Background work: scan batches, prepare them, AI analysis, import into Paperless, clean up.

Three threads: one for preparation and analysis (pdfium may only run in one thread), one for the import
(waits for Paperless and must not hold up new uploads), one for the scanner (one device, one pass at a
time). A fourth polls the inbox folder (app/inbox.py) if one is configured. The work steps themselves are
ordinary functions and can be tested without threads.

One module per use case: scan, prepare, analyze, sort, divide, importer, cleanup; worker.py holds the
queues and threads. This package exports the names the API and the tests use.
"""

from ..imaging import pdf_ops
from ..scanner import OUTCOME_ERROR
from ._common import (
    OUTCOME_CANCELLED,
    OUTCOME_LIMIT,
    SCAN_THUMB_PX,
    AskerFactory,
    PaperlessFactory,
    ScannerFactory,
    SorterFactory,
)
from .analyze import analyze_batch, apply_verdicts, reset_split
from .cleanup import clean_up
from .divide import divide_batch, divide_preview
from .importer import FILE_PREFIX, import_batch, retry_document
from .prepare import prepare
from .scan import discard_scan, scan_order, scan_pages, scan_side
from .sort import begin_sort, range_of, sort_batch, undo_sort
from .worker import Worker

__all__ = [
    "FILE_PREFIX",
    "OUTCOME_CANCELLED",
    "OUTCOME_ERROR",
    "OUTCOME_LIMIT",
    "SCAN_THUMB_PX",
    "AskerFactory",
    "PaperlessFactory",
    "ScannerFactory",
    "SorterFactory",
    "Worker",
    "analyze_batch",
    "apply_verdicts",
    "begin_sort",
    "clean_up",
    "discard_scan",
    "divide_batch",
    "divide_preview",
    "import_batch",
    "pdf_ops",
    "prepare",
    "range_of",
    "reset_split",
    "retry_document",
    "scan_order",
    "scan_pages",
    "scan_side",
    "sort_batch",
    "undo_sort",
]
