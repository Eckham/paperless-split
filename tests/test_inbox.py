"""Inbox folder: files the document scanner drops via SMB become batches."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from app import jobs
from app.config import Settings
from app.imaging import pdf_ops
from app.inbox import PATIENCE_S, Inbox, default_batch_name, has_eof_marker
from app.messages import translate
from app.models import REASON_BLANK, BatchStatus
from app.store import Store
from tests.conftest import idents, make_pdf


class Clock:
    """Adjustable clock: the tests do not wait, they move time forward."""

    def __init__(self) -> None:
        self.now = 1_795_000_000.0

    def __call__(self) -> float:
        return self.now

    def before_page(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def inbox(store: Store, tmp_path: Path, clock: Clock) -> Inbox:
    return Inbox(store, tmp_path / "inbox_dir", settle_s=10, max_pages=20, share="//server/split", clock=clock)


def test_file_becomes_a_batch_after_the_settle_time(inbox: Inbox, store: Store, clock: Clock) -> None:
    file = make_pdf(inbox.folder / "p_split_20261127_143210.pdf", [1, 2, 3])

    assert inbox.check() == []  # seen for the first time
    clock.before_page(6)
    assert inbox.check() == []  # has not settled long enough yet
    assert inbox.state()["waiting"] == 1
    clock.before_page(5)
    (sid,) = inbox.check()

    batch = store.load(sid)
    assert batch.name == default_batch_name(datetime.fromtimestamp(clock.now).astimezone())
    assert batch.name.startswith("Scan ") and len(batch.name) == len("Scan 27.11.2026 14:32")
    assert (batch.mode, batch.source, batch.source_file) == ("single", "inbox", "p_split_20261127_143210.pdf")
    assert (batch.status, batch.source_pages) == (BatchStatus.PREPARING, [3])
    assert idents(store.input_dir(sid) / "000.pdf") == [1, 2, 3]
    assert not file.exists() and inbox.state()["waiting"] == 0
    assert list(store.tmp_dir.iterdir()) == []
    assert inbox.check() == []  # nothing twice


def test_no_second_batch_after_a_crash(inbox: Inbox, store: Store, clock: Clock, monkeypatch) -> None:
    # The service crashes after creating the batch, before the file is deleted
    file = make_pdf(inbox.folder / "p_split_20261201.pdf", [1, 2])
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: None)
    inbox.check()
    clock.before_page(11)
    (sid,) = inbox.check()
    assert file.exists()
    monkeypatch.undo()

    # After the restart: the same file is only removed
    new = Inbox(store, inbox.folder, settle_s=10, max_pages=20, clock=clock)
    new.check()
    clock.before_page(11)
    assert new.check() == []
    assert not file.exists()
    assert [s.id for s in store.all()] == [sid]

    # A new file under the same name is a new scan
    make_pdf(inbox.folder / "p_split_20261201.pdf", [1, 2, 3])
    new.check()
    clock.before_page(11)
    assert len(new.check()) == 1


def test_growing_file_waits_until_it_is_complete(inbox: Inbox, store: Store, clock: Clock, tmp_path: Path):
    content = make_pdf(tmp_path / "fertig.pdf", [1, 2, 3, 4]).read_bytes()
    file = inbox.folder / "p_split_1.pdf"
    half = content[: len(content) * 3 // 4]
    file.write_bytes(half)  # the transfer is still running
    # pikepdf repairs the truncated file and reports a page count: being readable is not enough
    assert 0 < pdf_ops.page_count(file) <= 4 and not has_eof_marker(file)

    inbox.check()
    clock.before_page(11)
    # It has settled but is incomplete: it stays, becomes neither a batch nor rejected
    assert inbox.check() == []
    assert file.exists() and inbox.rejected() == [] and store.all() == []

    file.write_bytes(content)  # the rest has arrived
    assert inbox.check() == []  # the size has changed: the settle time starts over
    clock.before_page(9)
    assert inbox.check() == []
    clock.before_page(2)
    (sid,) = inbox.check()
    assert store.load(sid).source_pages == [4]


def test_unreadable_file_is_rejected_after_the_patience_period(inbox: Inbox, store: Store, clock: Clock) -> None:
    file = inbox.folder / "p_split_kaputt.pdf"
    file.write_bytes(b"%PDF-1.4\nkaputt\n%%EOF\n")

    inbox.check()
    clock.before_page(PATIENCE_S - 1)
    assert inbox.check() == [] and file.exists()
    clock.before_page(2)
    assert inbox.check() == []

    assert not file.exists() and (inbox.rejected_dir / "p_split_kaputt.pdf").is_file()
    (entry,) = inbox.rejected()
    assert entry["name"] == "p_split_kaputt.pdf"
    reason = translate(entry["reason"], "de")
    assert reason.startswith("Die Datei ") and "p_split_kaputt" not in reason
    assert datetime.fromisoformat(entry["when"]).timestamp() == clock.now
    assert store.all() == []
    state = inbox.state()
    assert (state["active"], state["waiting"], state["share"]) == (True, 0, "//server/split")
    assert state["rejected"] == [entry]


def test_aborted_transfer_is_rejected(inbox: Inbox, store: Store, clock: Clock, tmp_path: Path) -> None:
    content = make_pdf(tmp_path / "fertig.pdf", [1, 2, 3, 4]).read_bytes()
    (inbox.folder / "p_split_1.pdf").write_bytes(content[: len(content) * 3 // 4])
    inbox.check()
    clock.before_page(PATIENCE_S + 1)
    assert inbox.check() == [] and store.all() == []
    (entry,) = inbox.rejected()
    assert "unvollständig" in translate(entry["reason"], "de")


def test_same_name_is_not_overwritten_in_the_rejected_folder(inbox: Inbox, clock: Clock) -> None:
    for content in (b"%PDF-1.4 eins", b"%PDF-1.4 zwei"):
        (inbox.folder / "scan.pdf").write_bytes(content)
        inbox.check()
        clock.before_page(PATIENCE_S + 1)
        inbox.check()

    assert sorted(p.name for p in inbox.rejected_dir.iterdir()) == ["scan-1.pdf", "scan.pdf"]
    assert [e["name"] for e in inbox.rejected()] == ["scan-1.pdf", "scan.pdf"]  # newest first
    assert (inbox.rejected_dir / "scan-1.pdf").read_bytes() == b"%PDF-1.4 zwei"


def test_foreign_file_and_too_many_pages(inbox: Inbox, store: Store, clock: Clock) -> None:
    (inbox.folder / "bild.jpg").write_bytes(b"\xff\xd8\xff\xe0 kein pdf")
    make_pdf(inbox.folder / "riesig.PDF", list(range(1, 22)))  # 21 pages, 20 are allowed

    inbox.check()
    clock.before_page(11)
    assert inbox.check() == []
    # Too many pages is clear at once, the foreign file still gets time
    assert [e["name"] for e in inbox.rejected()] == ["riesig.PDF"]
    assert "21 Seiten" in translate(inbox.rejected()[0]["reason"], "de")
    assert (inbox.folder / "bild.jpg").exists()

    clock.before_page(PATIENCE_S)
    inbox.check()
    assert [e["name"] for e in inbox.rejected()] == ["bild.jpg", "riesig.PDF"]
    assert "kein PDF" in translate(inbox.rejected()[0]["reason"], "de")
    assert store.all() == []


def test_delete_rejected_files(inbox: Inbox, clock: Clock) -> None:
    (inbox.folder / "a.pdf").write_bytes(b"%PDF-1.4 a")
    inbox.check()
    clock.before_page(PATIENCE_S + 1)
    inbox.check()
    assert len(inbox.rejected()) == 1

    assert inbox.clear_rejected() == 1
    assert inbox.rejected() == [] and list(inbox.rejected_dir.iterdir()) == []
    assert inbox.clear_rejected() == 0


def test_manually_deleted_file_disappears_from_the_list(inbox: Inbox, clock: Clock) -> None:
    (inbox.folder / "a.pdf").write_bytes(b"%PDF-1.4 a")
    inbox.check()
    clock.before_page(PATIENCE_S + 1)
    inbox.check()
    (inbox.rejected_dir / "a.pdf").unlink()  # deleted via the share
    assert inbox.rejected() == []


def test_hidden_files_and_subfolders_stay(inbox: Inbox, store: Store, clock: Clock) -> None:
    make_pdf(inbox.folder / ".halb.pdf", [1])
    (inbox.folder / "unterordner").mkdir()
    make_pdf(inbox.folder / "unterordner" / "x.pdf", [1])

    inbox.check()
    clock.before_page(PATIENCE_S + 1)
    assert inbox.check() == []
    assert store.all() == [] and inbox.rejected() == [] and inbox.state()["waiting"] == 0
    assert (inbox.folder / ".halb.pdf").exists() and (inbox.folder / "unterordner" / "x.pdf").exists()


def test_several_files_become_separate_batches(inbox: Inbox, store: Store, clock: Clock) -> None:
    make_pdf(inbox.folder / "p_split_2.pdf", [4, 5])
    make_pdf(inbox.folder / "p_split_1.pdf", [1, 2, 3])
    inbox.check()
    clock.before_page(11)
    ids = inbox.check()
    assert [store.load(i).source_file for i in ids] == ["p_split_1.pdf", "p_split_2.pdf"]
    assert [store.load(i).source_pages for i in ids] == [[3], [2]]


def test_inbox_batch_runs_through_preparation(inbox: Inbox, store: Store, settings: Settings, clock: Clock):
    # Duplex from the device: pages in reading order, back side 2 is blank
    make_pdf(inbox.folder / "p_split_1.pdf", [1, 2, 3, 4], empty={2})
    inbox.check()
    clock.before_page(11)
    (sid,) = inbox.check()

    jobs.prepare(store, settings, sid)
    batch = store.load(sid)
    assert batch.status == BatchStatus.ANALYZING
    assert idents(store.merged(sid)) == [1, 2, 3, 4]  # order unchanged, nothing interleaved
    assert [s.removed for s in batch.pages] == [False, True, False, False]
    assert batch.pages[1].removed_reason == REASON_BLANK
    assert not store.input_dir(sid).exists()


def test_settings(tmp_path: Path) -> None:
    assert Settings.from_env({}).inbox_dir is None
    assert Settings.from_env({"INBOX_DIR": "  "}).inbox_dir is None
    s = Settings.from_env({"INBOX_DIR": "/data/eingangsordner", "INBOX_SETTLE_SECONDS": "15", "INBOX_SHARE": " x "})
    assert (s.inbox_dir, s.inbox_settle_s, s.inbox_share) == (Path("/data/eingangsordner"), 15.0, "x")
    with pytest.raises(ValueError, match="INBOX_SETTLE_SECONDS"):
        Settings.from_env({"INBOX_SETTLE_SECONDS": "0"})

    excluded = Settings(data_dir=tmp_path / "data")
    assert Inbox.from_settings(excluded, Store(excluded.data_dir)) is None
    enabled = Settings(data_dir=tmp_path / "data", inbox_dir=tmp_path / "single", inbox_settle_s=3, max_pages=7)
    inbox = Inbox.from_settings(enabled, Store(enabled.data_dir))
    assert (inbox.folder, inbox.settle_s, inbox.max_pages) == (tmp_path / "single", 3, 7)
    assert inbox.rejected_dir.is_dir()


def test_worker_sends_new_batches_into_preparation(store: Store, settings: Settings, tmp_path: Path) -> None:
    inbox = Inbox(store, tmp_path / "inbox_dir", settle_s=0.05, max_pages=20)
    worker = jobs.Worker(settings, store, inbox=inbox)
    worker.INBOX_INTERVAL_S = 0.02
    planned: list[str] = []
    worker.schedule_preparation = planned.append  # check only this thread, without preparation and AI
    make_pdf(inbox.folder / "p_split_1.pdf", [1, 2])

    thread = threading.Thread(target=worker._run_inbox, daemon=True)
    thread.start()
    try:
        end = time.monotonic() + 5
        while not planned and time.monotonic() < end:
            time.sleep(0.02)
    finally:
        worker.stop()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert len(planned) == 1 and store.load(planned[0]).source == "inbox"
