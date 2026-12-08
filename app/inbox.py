"""Inbox folder: PDFs that a document scanner drops via SMB become batches.

The folder is usually a network share. The device writes a file over several seconds. It only counts as
arrived when size and modification time stay the same for a while, the end of file marker (%%EOF) is there
and it can be read as a PDF. Every file becomes a batch of its own in mode "single": a duplex scanner
delivers front and back sides in reading order already. Whatever cannot be taken moves to the subfolder
"rejected" and shows up in the interface with the reason.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .imaging import pdf_ops
from .messages import DEFAULT, M, Message, Text, message_from, without_filename
from .models import Batch
from .store import Store, write_atomic

log = logging.getLogger(__name__)

REJECTED_DIR = "rejected"
# A PDF may stay unreadable, or a foreign file may lie around, for this long (the transfer can stall)
# before it is rejected
PATIENCE_S = 120.0
REJECTED_MAX = 50
TAIL_BYTES = 2048  # the end marker of a PDF must be within this tail of the file


@dataclass
class _Seen:
    size: int
    modified_ns: int
    quiet_since: float  # size and modification time have been the same since this moment


def has_eof_marker(file: Path) -> bool:
    """Checks whether the PDF has arrived completely.

    Being readable is not enough: pikepdf silently repairs a truncated file and then reports only the
    pages that are already there. A complete PDF ends with the marker %%EOF.
    """
    with open(file, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        return b"%%EOF" in f.read()


def default_batch_name(when: datetime, language: str = DEFAULT) -> str:
    """Provisional name of a batch from the inbox folder. The user renames it in the interface."""
    return f"Scan {when:%d.%m.%Y %H:%M}" if language == "de" else f"Scan {when:%Y-%m-%d %H:%M}"


class Inbox:
    """Watches the inbox folder. `check` runs in the background thread, the queries come from web requests."""

    def __init__(
        self,
        store: Store,
        folder: Path,
        settle_s: float,
        max_pages: int,
        share: str = "",
        language: str = DEFAULT,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.folder = folder
        self.rejected_dir = folder / REJECTED_DIR
        self.settle_s = settle_s
        self.max_pages = max_pages
        self.share = share
        self.language = language  # language of the batches from this folder (AI reasons)
        self._clock = clock
        self._ledger_file = store.data_dir / "inbox-rejected.json"
        self._seen: dict[str, _Seen] = {}
        self._mutex = threading.Lock()
        self.rejected_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_settings(cls, settings: Settings, store: Store) -> Inbox | None:
        """Inbox according to the settings. None if no folder is configured."""
        if settings.inbox_dir is None:
            return None
        return cls(
            store,
            settings.inbox_dir,
            settings.inbox_settle_s,
            settings.max_pages,
            settings.inbox_share,
            settings.default_language,
        )

    # --- Watching ----------------------------------------------------------

    def _files(self) -> list[Path]:
        """Files directly in the folder, without subfolders and without hidden files."""
        try:
            return sorted(p for p in self.folder.iterdir() if p.is_file() and not p.name.startswith("."))
        except OSError:
            log.exception("Inbox folder %s is not readable", self.folder)
            return []

    def check(self) -> list[str]:
        """One pass over the folder. Returns the IDs of the newly created batches."""
        now = self._clock()
        new: list[str] = []
        existing: set[str] = set()
        for file in self._files():
            existing.add(file.name)
            try:
                stat = file.stat()
                seen = self._seen.get(file.name)
                if seen is None or (seen.size, seen.modified_ns) != (stat.st_size, stat.st_mtime_ns):
                    self._seen[file.name] = _Seen(stat.st_size, stat.st_mtime_ns, now)
                    continue
                quiet = now - seen.quiet_since
                if quiet < self.settle_s:
                    continue
                batch = self._ingest(file, now, quiet)
                if batch is not None:
                    new.append(batch.id)
            except FileNotFoundError:
                continue  # deleted or renamed between listing and reading
            except Exception:
                # One file must not hold up the others; the next pass tries again
                log.exception("File %s from the inbox folder could not be processed", file.name)
        for name in set(self._seen) - existing:
            del self._seen[name]
        return new

    def _ingest(self, file: Path, now: float, quiet: float) -> Batch | None:
        """Turns a settled file into a batch. None if it is not taken (yet)."""
        patience_over = quiet >= max(PATIENCE_S, self.settle_s)
        if file.suffix.lower() != ".pdf":
            if patience_over:
                self._reject(file, now, M("inbox.not_a_pdf"))
            return None
        if not has_eof_marker(file):
            # The transfer is still running or was aborted: only reject after a while
            if patience_over:
                self._reject(file, now, M("inbox.incomplete"))
            return None
        try:
            pages = pdf_ops.page_count(file)
        except pdf_ops.PdfInputError as error:
            if patience_over:
                # The message names the file; the interface already shows the name before it, so here it says "The file"
                self._reject(file, now, without_filename(message_from(error)))
            return None
        if pages > self.max_pages:
            self._reject(file, now, M("inbox.too_many_pages", pages=pages, max=self.max_pages))
            return None

        # If the service crashed after creating the batch but before deleting the file, the file is still here
        stat = file.stat()
        stamp = f"{stat.st_size}:{stat.st_mtime_ns}"
        already = self._already_ingested(file.name, stamp)
        if already is not None:
            log.info("File %s already is batch %s, it is only removed", file.name, already)
            file.unlink(missing_ok=True)
            self._seen.pop(file.name, None)
            return None

        # Copy instead of move: if the service crashes halfway, the file is still in the inbox folder
        staging = self.store.tmp_dir / uuid.uuid4().hex
        staging.mkdir()
        try:
            shutil.copyfile(file, staging / "000.pdf")
            batch = self.store.create_from_files(
                default_batch_name(datetime.fromtimestamp(now).astimezone(), self.language),
                "single",
                True,
                staging,
                [pages],
                source="inbox",
                source_file=file.name,
                source_stamp=stamp,
                language=self.language,
            )
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        file.unlink(missing_ok=True)
        self._seen.pop(file.name, None)
        log.info("Batch %s created from the inbox folder (%s, %s pages)", batch.id, file.name, pages)
        return batch

    def _already_ingested(self, name: str, stamp: str) -> str | None:
        """ID of the batch created from exactly this file (name, size, modification time), otherwise None."""
        for batch in self.store.all():
            if batch.source == "inbox" and batch.source_file == name and batch.source_stamp == stamp:
                return batch.id
        return None

    # --- Rejected files ----------------------------------------------------

    def _reject(self, file: Path, now: float, reason: Text) -> None:
        dest = self.rejected_dir / file.name
        no = 1
        while dest.exists():
            dest = self.rejected_dir / f"{file.stem}-{no}{file.suffix}"
            no += 1
        os.replace(file, dest)
        self._seen.pop(file.name, None)
        entry = {
            "name": dest.name,
            "when": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
            "reason": reason.model_dump() if isinstance(reason, Message) else reason,
        }
        with self._mutex:
            ledger = [*self._read_ledger(), entry][-REJECTED_MAX:]
            write_atomic(self._ledger_file, json.dumps(ledger, ensure_ascii=False, indent=1))
        log.warning("File %s from the inbox folder rejected: %s", file.name, reason)

    def _read_ledger(self) -> list[dict[str, str]]:
        try:
            ledger = json.loads(self._ledger_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return []
        return [e for e in ledger if isinstance(e, dict) and isinstance(e.get("name"), str)]

    def rejected(self) -> list[dict[str, str]]:
        """Rejected files that are still in the subfolder "rejected", newest first."""
        with self._mutex:
            ledger = self._read_ledger()
        return [e for e in reversed(ledger) if (self.rejected_dir / e["name"]).is_file()]

    def clear_rejected(self) -> int:
        """Deletes all files in the subfolder "rejected". Returns their number."""
        count = 0
        with self._mutex:
            for file in self.rejected_dir.iterdir():
                if file.is_file():
                    file.unlink(missing_ok=True)
                    count += 1
            self._ledger_file.unlink(missing_ok=True)
        return count

    # --- Status ------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        """Status of the inbox folder for the interface: folder, waiting files and rejected files."""
        return {
            "active": True,
            "folder": str(self.folder),
            "share": self.share,
            "settle_s": self.settle_s,
            "waiting": len(self._files()),
            "rejected": self.rejected(),
        }
