"""Storage of the batches: one directory per batch under <data>/batches/<id>/ with state.json, merged.pdf and images.

Deliberately no database: one user, few batches, the state stays readable and is part of the backup.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .messages import DEFAULT, M
from .models import Batch, BatchStatus, DocStatus

log = logging.getLogger(__name__)

_ID_PATTERN = re.compile(r"^[0-9a-f]{12}$")
IMAGE_KINDS = ("thumb", "large", "thumb_raw", "large_raw")


class BatchMissing(KeyError):
    """The batch does not exist (any more)."""


class BatchBusy(Exception):
    """The batch cannot be deleted right now. The message is meant for the user."""


class Store:
    """Keeps batches on disk: one directory per batch with state.json, the PDFs and the page images.

    Also keeps the monthly AI cost ledger (costs.json).
    """

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.batches_dir = data_dir / "batches"
        self.tmp_dir = data_dir / "tmp"
        self.costs_file = data_dir / "costs.json"
        self.batches_dir.mkdir(parents=True, exist_ok=True)
        # Remove leftovers of aborted uploads
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.RLock] = {}
        self._guard = threading.Lock()
        self._remove_orphans()

    def _remove_orphans(self) -> None:
        """Deletes batch directories without state.json.

        They appear when a batch is deleted while a background thread is still working for it: the thread
        recreates the directory when saving a scan or preview image, before it notices that the batch is gone.
        A batch without state.json never appears otherwise (create() and branch_off() write it first or under tmp).
        """
        for directory in self.batches_dir.iterdir():
            if directory.is_dir() and _ID_PATTERN.fullmatch(directory.name) and not (directory / "state.json").exists():
                log.warning("Removed orphaned batch directory %s", directory.name)
                shutil.rmtree(directory, ignore_errors=True)

    # --- Paths -------------------------------------------------------------

    def path(self, batch_id: str) -> Path:
        """Directory of a batch. The ID is validated so that no foreign path can result."""
        if not _ID_PATTERN.fullmatch(batch_id):
            raise BatchMissing(batch_id)
        return self.batches_dir / batch_id

    def merged(self, batch_id: str) -> Path:
        """The merged PDF of a batch, the source of all pages and documents."""
        return self.path(batch_id) / "merged.pdf"

    def input_dir(self, batch_id: str) -> Path:
        """Uploaded files of a batch until they are merged."""
        return self.path(batch_id) / "input"

    def image(self, batch_id: str, page: int, kind: str) -> Path:
        """Preview image of a page; `kind` is one of IMAGE_KINDS."""
        # *_raw: the page without deskewing, only present for pages scanned at an angle
        if kind not in IMAGE_KINDS:
            raise ValueError(kind)
        return self.path(batch_id) / kind / f"{page:04d}.jpg"

    def scan_dir(self, batch_id: str) -> Path:
        """Raw data from the scanner (one JPEG file per page) until it has become merged.pdf."""
        return self.path(batch_id) / "scan"

    def scan_side_dir(self, batch_id: str, bundle: int, side: str) -> Path:
        """Directory with the scanned pages of one side of a bundle."""
        if side not in ("front", "back") or not 1 <= bundle <= 999:
            raise ValueError((bundle, side))
        return self.scan_dir(batch_id) / f"b{bundle:03d}-{side}"

    def scan_image(self, batch_id: str, bundle: int, side: str, page: int, kind: str = "full") -> Path:
        """A scanned page as JPEG, in full size or as thumbnail (`kind` "full" or "thumb")."""
        if kind not in ("full", "thumb") or not 1 <= page <= 9999:
            raise ValueError((page, kind))
        extension = ".jpg" if kind == "full" else ".t.jpg"
        return self.scan_side_dir(batch_id, bundle, side) / f"{page:04d}{extension}"

    def document(self, batch_id: str, no: int) -> Path:
        """PDF of document number `no` of a batch, as it goes to Paperless."""
        return self.path(batch_id) / "documents" / f"{no:03d}.pdf"

    # --- State -------------------------------------------------------------

    def _lock(self, batch_id: str) -> threading.RLock:
        with self._guard:
            return self._locks.setdefault(batch_id, threading.RLock())

    @staticmethod
    def new_id() -> str:
        """A new random batch ID, 12 hex characters."""
        return uuid.uuid4().hex[:12]

    def create(self, name: str, mode: str, back_reversed: bool, language: str = DEFAULT) -> Batch:
        """Creates an empty batch and saves it."""
        batch = Batch(
            id=self.new_id(),
            name=name,
            mode=mode,
            back_reversed=back_reversed,
            language=language,
            created=datetime.now().astimezone(),
        )
        self.path(batch.id).mkdir(parents=True)
        self.save(batch)
        return batch

    def create_from_files(
        self,
        name: str,
        mode: str,
        back_reversed: bool,
        staging: Path,
        pages: list[int],
        source: str = "upload",
        source_file: str = "",
        source_stamp: str = "",
        language: str = DEFAULT,
    ) -> Batch:
        """Creates a batch and takes over the directory `staging` (000.pdf, 001.pdf …) as its input.

        `pages` is the page count per file. The directory is moved and must be on the same
        file system (tmp_dir).
        """
        batch = self.create(name, mode, back_reversed, language)
        batch.source_pages = pages
        batch.source = source
        batch.source_file = source_file
        batch.source_stamp = source_stamp
        shutil.move(str(staging), str(self.input_dir(batch.id)))
        self.save(batch)
        return batch

    def branch_off(self, source_id: str, branch: Batch, pages: Iterable[int]) -> None:
        """Creates the batch `branch` and gives it merged.pdf and the images of the given pages of `source_id`.

        The files are hard-linked and take no extra space; if that is not possible, they are copied. The
        pages keep their numbers (Page.id = page in merged.pdf), so the new batch gets the whole
        file. The directory is built completely under tmp and only then becomes a batch: a half-built batch
        never shows up in the list.
        """
        dest = self.tmp_dir / f"part-{branch.id}"
        dest.mkdir()
        try:
            _link(self.merged(source_id), dest / "merged.pdf")
            for page in pages:
                for kind in IMAGE_KINDS:
                    image = self.image(source_id, page, kind)
                    if image.is_file():
                        (dest / kind).mkdir(exist_ok=True)
                        _link(image, dest / kind / image.name)
            write_atomic(dest / "state.json", branch.model_dump_json(indent=1))
            os.rename(dest, self.path(branch.id))
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            raise

    def remove_images(self, batch_id: str, pages: Iterable[int]) -> None:
        """Deletes the images of pages that no longer belong to this batch."""
        for page in pages:
            for kind in IMAGE_KINDS:
                self.image(batch_id, page, kind).unlink(missing_ok=True)

    def load(self, batch_id: str) -> Batch:
        """Reads the state of a batch.

        Raises:
            BatchMissing: The batch does not exist (any more).
        """
        file = self.path(batch_id) / "state.json"
        try:
            return Batch.model_validate_json(file.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise BatchMissing(batch_id) from error

    def save(self, batch: Batch) -> None:
        """Writes atomically: a temporary file first, then rename."""
        directory = self.path(batch.id)
        if not directory.is_dir():
            raise BatchMissing(batch.id)
        write_atomic(directory / "state.json", batch.model_dump_json(indent=1))

    @contextmanager
    def edit(self, batch_id: str) -> Iterator[Batch]:
        """Load, change, save under one lock per batch.

        Web requests and background jobs change the same state.
        """
        with self._lock(batch_id):
            batch = self.load(batch_id)
            yield batch
            self.save(batch)

    def all(self) -> list[Batch]:
        """All readable batches, newest first; directories without a readable state.json are skipped."""
        batch: list[Batch] = []
        for directory in self.batches_dir.iterdir():
            try:
                batch.append(self.load(directory.name))
            except (BatchMissing, ValueError):
                continue  # not a batch directory or unreadable state
        return sorted(batch, key=lambda s: s.created, reverse=True)

    def delete(self, batch_id: str) -> None:
        """Deletes a batch.

        Not while documents are on their way to Paperless: they would arrive there anyway, only without the
        source note and without a trace here. Failed documents do not hold the batch.
        """
        with self._lock(batch_id):
            directory = self.path(batch_id)
            if not directory.is_dir():
                raise BatchMissing(batch_id)
            try:
                batch = self.load(batch_id)
            except (BatchMissing, ValueError):
                batch = None  # unreadable state: can still be deleted
            if (
                batch is not None
                and batch.status == BatchStatus.IMPORTING
                and any(d.status in (DocStatus.WAITING, DocStatus.RUNNING) for d in batch.documents)
            ):
                raise BatchBusy(M("batch.busy"))
            shutil.rmtree(directory)

    def used_bytes(self) -> int:
        """Disk space used by all batches, counting hard-linked files once."""
        total = 0
        numbered: set[tuple[int, int]] = set()  # divided batches link the same file: count it only once
        for root, _, files in os.walk(self.batches_dir):
            for name in files:
                try:
                    state = (Path(root) / name).stat()
                except OSError:
                    continue
                if (state.st_dev, state.st_ino) not in numbered:
                    numbered.add((state.st_dev, state.st_ino))
                    total += state.st_size
        return total

    # --- Cost ledger -------------------------------------------------------

    def record_cost(self, month: str, usd: float, pages: int) -> None:
        """Sums AI costs per month (YYYY-MM). Kept even when batches are deleted."""
        with self._guard:
            ledger = self.costs()
            entry = ledger.setdefault(month, {"usd": 0.0, "analyses": 0, "pages": 0})
            entry["usd"] = round(entry["usd"] + usd, 6)
            entry["analyses"] += 1
            entry["pages"] += pages
            write_atomic(self.costs_file, json.dumps(ledger, indent=1))

    def costs(self) -> dict[str, dict[str, float]]:
        """The cost ledger: per month (YYYY-MM) the USD, the number of analyses and pages."""
        try:
            return json.loads(self.costs_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}


def _link(source: Path, dest: Path) -> None:
    """Hard link where the file system supports it, otherwise a copy."""
    try:
        os.link(source, dest)
    except OSError:
        shutil.copy2(source, dest)


def write_atomic(dest: Path, content: str) -> None:
    """Writes a text file so that readers see either the old or the new content, never a part."""
    temp = dest.with_suffix(dest.suffix + ".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, dest)
