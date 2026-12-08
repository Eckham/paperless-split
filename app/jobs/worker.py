"""The worker: queues and background threads that run the jobs."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable

from .. import llm
from ..ai.sorter import ArrangeFn, ReadFn, Sorter
from ..ai.splitter import Asker, AskFn
from ..config import Settings
from ..inbox import Inbox
from ..messages import M
from ..models import BatchStatus, DocStatus
from ..paperless import PaperlessClient
from ..scanner import ScannerClient
from ..store import BatchMissing, Store
from ._common import OUTCOME_CANCELLED, AskerFactory, PaperlessFactory, ScannerFactory, SorterFactory
from .analyze import analyze_batch
from .cleanup import clean_up
from .importer import import_batch
from .prepare import prepare
from .scan import scan_side
from .sort import sort_batch

log = logging.getLogger(__name__)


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
