from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import jobs
from app.ai.sorter import Move, Ordering, PageProfile, ProfileResult
from app.ai.splitter import AiError, Usage, WindowResult
from app.config import Settings
from app.models import (
    NAME_MAX,
    REASON_BLANK,
    REASON_SEPARATOR,
    BatchStatus,
    DocStatus,
    build_documents,
    part_name,
)
from app.paperless import PaperlessError, TaskState
from app.store import Store
from tests.conftest import create_batch, idents
from tests.test_sorter import profile
from tests.test_splitter import verdict

# Three sheets: front sides 1, 3, 5; back sides 2 (blank), 4, 6 (blank), in reversed order after turning over
FRONT, BACK, EMPTY = [1, 3, 5], [6, 4, 2], {2, 6}


def prepared(store: Store, settings: Settings, tmp_path: Path) -> str:
    batch = create_batch(store, tmp_path, FRONT, BACK, EMPTY)
    jobs.prepare(store, settings, batch.id)
    return batch.id


def factory(replies):
    """Fake asker: replies(positions) returns the verdicts of a window."""

    def build(image_for, language="de"):
        def question(positions: list[int]) -> tuple[WindowResult, Usage]:
            assert all(image_for(p)[:2] == b"\xff\xd8" for p in positions)  # real JPEGs
            return WindowResult(pages=replies(positions)), Usage(10_000, 1_000)

        return question

    return build


def test_preparation(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = prepared(store, settings, tmp_path)
    batch = store.load(sid)
    assert batch.status == BatchStatus.ANALYZING
    assert idents(store.merged(sid)) == [1, 2, 3, 4, 5, 6]
    assert [s.id for s in batch.pages] == [1, 2, 3, 4, 5, 6]
    assert [s.removed for s in batch.pages] == [False, True, False, False, False, True]
    assert batch.pages[1].removed_reason == REASON_BLANK
    assert batch.blank_detected == 2
    assert batch.pages[0].doc_start and not any(s.doc_start for s in batch.pages[1:])
    assert store.image(sid, 6, "thumb").is_file() and store.image(sid, 6, "large").is_file()
    assert not store.input_dir(sid).exists()


def test_preparation_with_unreadable_file_sets_error(store: Store, settings: Settings) -> None:
    batch = store.create("Kaputt", "single", True)
    store.input_dir(batch.id).mkdir()
    (store.input_dir(batch.id) / "000.pdf").write_bytes(b"%PDF-1.7 abgeschnitten")
    jobs.prepare(store, settings, batch.id)
    batch = store.load(batch.id)
    assert batch.status == BatchStatus.FAILED
    assert batch.error


def test_analysis_sets_split_points_and_skips_blank_pages(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = prepared(store, settings, tmp_path)
    asked: list[list[int]] = []

    # Candidates are the pages 1, 3, 4, 5 (positions 0-3): page 4 starts a new document, uncertain
    def replies(positions: list[int]):
        asked.append(positions)
        return [
            verdict(1, doc_start=True, reason="Stapelanfang"),
            verdict(2, reason="Seite 2 von 2"),
            verdict(3, doc_start=True, confidence="low", reason="Gleicher Absender, neue Nummer"),
            verdict(4, confidence="medium", reason="Anlage ohne Briefkopf"),
        ]

    jobs.analyze_batch(store, settings, sid, factory(replies))
    batch = store.load(sid)
    assert asked == [[0, 1, 2, 3]]
    assert batch.status == BatchStatus.REVIEW
    assert batch.ai.finished and not batch.ai.error
    assert batch.ai.cost_usd == pytest.approx(0.03)  # 10k * $2 + 1k * $10 per million
    by_id = {s.id: s for s in batch.pages}
    assert [s.id for s in batch.pages if s.doc_start] == [1, 4]
    assert by_id[1].ai is None and by_id[1].title == "Dok 1"
    assert (by_id[4].ai.confidence, by_id[4].title) == ("low", "Dok 3")
    assert by_id[5].ai.confidence == "medium" and not by_id[5].doc_start
    assert by_id[2].ai is None  # the blank page was not asked about
    assert [d.pages for d in build_documents(batch.pages)] == [[1, 3], [4, 5]]
    assert batch.suggestion == batch.pages
    month = datetime.now().strftime("%Y-%m")
    assert store.costs()[month] == {"usd": 0.03, "analyses": 1, "pages": 4}


def test_a_model_without_a_price_still_counts_in_the_ledger(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = prepared(store, settings, tmp_path)
    free = replace(settings, ai_provider="ollama", model="bild:7b", effort="", ollama_base_url="http://ollama:11434")
    jobs.analyze_batch(
        store, free, sid, factory(lambda positions: [verdict(p + 1, doc_start=p == 0) for p in positions])
    )
    batch = store.load(sid)
    assert batch.ai.finished and (batch.ai.provider, batch.ai.cost_usd) == ("ollama", 0.0)
    assert batch.ai.input_tokens == 10_000
    month = datetime.now().strftime("%Y-%m")
    assert store.costs()[month] == {"usd": 0.0, "analyses": 1, "pages": 4}

    # If the model was never reached, nothing is counted
    def broken(image_for, language="de"):
        def question(positions: list[int]):
            raise AiError("Die Ollama-API ist nicht erreichbar.")

        return question

    jobs.analyze_batch(store, free, sid, broken)
    assert store.costs()[month]["analyses"] == 1


def test_analysis_separator_sheet_is_removed_and_splits(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = prepared(store, settings, tmp_path)

    # The AI attaches the boundary to the separator sheet (page 3) instead of the page after it
    def replies(positions: list[int]):
        return [
            verdict(1, doc_start=True),
            verdict(2, doc_start=True, reason="separator", separator=True),
            verdict(3, reason="Folgeseite"),
            verdict(4),
        ]

    jobs.analyze_batch(store, settings, sid, factory(replies))
    by_id = {s.id: s for s in store.load(sid).pages}
    assert (by_id[3].removed, by_id[3].removed_reason, by_id[3].doc_start) == (True, REASON_SEPARATOR, False)
    assert by_id[4].doc_start and by_id[4].ai.reason == "separator"
    assert not by_id[5].doc_start


def test_analysis_error_leaves_batch_reviewable(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = prepared(store, settings, tmp_path)

    def broken(image_for, language="de"):
        def question(positions: list[int]):
            raise AiError("Die Anthropic-API ist nicht erreichbar.")

        return question

    jobs.analyze_batch(store, settings, sid, broken)
    batch = store.load(sid)
    assert batch.status == BatchStatus.REVIEW
    assert str(batch.ai.error) == "Die Anthropic-API ist nicht erreichbar."
    assert [s.id for s in batch.pages if s.doc_start] == [1]


def test_analysis_without_key(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = prepared(store, settings, tmp_path)
    jobs.analyze_batch(store, replace(settings, anthropic_api_key=""), sid, factory(lambda p: []))
    batch = store.load(sid)
    assert "Für die Anthropic-API ist kein Schlüssel hinterlegt (ANTHROPIC_API_KEY" in str(batch.ai.error)
    assert (batch.ai.provider, batch.ai.model) == ("anthropic", "claude-sonnet-5-5")

    ollama = replace(settings, ai_provider="ollama", model="bild:7b", effort="")
    jobs.analyze_batch(store, ollama, sid, factory(lambda p: []))
    batch = store.load(sid)
    assert "Für die Ollama-API ist keine Adresse hinterlegt (OLLAMA_BASE_URL" in str(batch.ai.error)
    assert (batch.ai.provider, batch.ai.model) == ("ollama", "bild:7b")


def test_new_analysis_discards_old_suggestions_but_not_manual_work(
    store: Store, settings: Settings, tmp_path: Path
) -> None:
    sid = prepared(store, settings, tmp_path)
    with store.edit(sid) as batch:
        by_id = {s.id: s for s in batch.pages}
        by_id[3].removed, by_id[3].removed_reason = True, REASON_SEPARATOR  # earlier AI decision
        by_id[4].removed, by_id[4].removed_reason = True, "manual"
        by_id[5].doc_start, by_id[5].title, by_id[5].rotation = True, "old", 90

    # Candidates: 1, 3 (the separator sheet is judged again), 5. Page 4 stays deleted.
    jobs.analyze_batch(store, settings, sid, factory(lambda p: [verdict(1, doc_start=True), verdict(2), verdict(3)]))
    by_id = {s.id: s for s in store.load(sid).pages}
    assert not by_id[3].removed
    assert by_id[4].removed and by_id[4].removed_reason == "manual"
    assert (by_id[5].doc_start, by_id[5].title, by_id[5].rotation) == (False, "", 90)


# --- Import ---


class FakePaperless:
    def __init__(self, states: dict[str, list[TaskState]] | None = None, tags_error: str = "") -> None:
        self.uploaded: list[tuple[str, str, list[int], list[int]]] = []
        self.notes: list[tuple[int, str]] = []
        self.states = states or {}
        self.tags_error = tags_error
        self.upload_error: set[int] = set()

    def tag_ids(self, names: list[str]) -> list[int]:
        if self.tags_error:
            raise PaperlessError(self.tags_error)
        return [7 for _ in names]

    def upload_pdf(self, file: Path, title: str, tag_ids: list[int], filename: str) -> str:
        no = len(self.uploaded) + 1
        if no in self.upload_error:
            self.upload_error.discard(no)
            raise PaperlessError("Paperless ist nicht erreichbar.")
        self.uploaded.append((filename, title, tag_ids, idents(file)))
        return f"task-{filename[-7:-4]}"

    def task(self, task_id: str) -> TaskState:
        sequence = self.states.get(task_id)
        if sequence is None:
            return TaskState(complete=True, success=True, document_id=1200 + int(task_id[-3:]))
        return sequence.pop(0) if len(sequence) > 1 else sequence[0]

    def note(self, document_id: int, text: str) -> None:
        self.notes.append((document_id, text))


def in_import(store: Store, settings: Settings, tmp_path: Path, tag_mode: str = "manual") -> str:
    sid = prepared(store, settings, tmp_path)
    with store.edit(sid) as batch:
        by_id = {s.id: s for s in batch.pages}
        by_id[1].title = "Rechnung"
        by_id[4].doc_start = True
        by_id[4].rotation = 90
        batch.documents = build_documents(batch.pages)
        batch.tag_mode = tag_mode
        batch.status = BatchStatus.IMPORTING
    return sid


def test_import_uploads_and_attaches_note(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path)
    paperless = FakePaperless(states={"task-001": [TaskState(complete=False), TaskState(True, True, 1201)]})
    pauses: list[float] = []
    jobs.import_batch(store, settings, sid, paperless, wait_for=pauses.append)

    batch = store.load(sid)
    assert batch.status == BatchStatus.IMPORTED and batch.imported_at is not None
    assert [(d.status, d.paperless_id) for d in batch.documents] == [
        (DocStatus.IMPORTED, 1201),
        (DocStatus.IMPORTED, 1202),
    ]
    assert paperless.uploaded == [
        ("PaperlessSplit - Ordner Test - 001.pdf", "Rechnung", [7], [1, 3]),
        ("PaperlessSplit - Ordner Test - 002.pdf", "Ordner Test – Dokument 2", [7], [4, 5]),
    ]
    assert paperless.notes == [(1202, "Herkunft: Ordner Test"), (1201, "Herkunft: Ordner Test")]
    assert pauses == [3.0]


def test_import_without_tag_and_without_note(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path, tag_mode="none")
    paperless = FakePaperless(tags_error="darf nicht aufgerufen werden")
    jobs.import_batch(store, replace(settings, note_enabled=False), sid, paperless, wait_for=lambda s: None)
    assert store.load(sid).status == BatchStatus.IMPORTED
    assert [h[2] for h in paperless.uploaded] == [[], []]
    assert paperless.notes == []


def test_import_duplicate_and_error(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path)
    duplicate = TaskState(True, False, None, "Not consuming x.pdf: It is a duplicate of Rechnung (#1042).")
    paperless = FakePaperless(
        states={"task-001": [duplicate], "task-002": [TaskState(True, False, None, "OCR kaputt")]}
    )
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)

    batch = store.load(sid)
    first_item, second_item = batch.documents
    assert (first_item.status, first_item.paperless_id) == (DocStatus.DUPLICATE, 1042)
    assert second_item.status == DocStatus.FAILED and "OCR kaputt" in str(second_item.message)
    assert batch.status == BatchStatus.IMPORTING  # one document still needs a decision


def test_import_tag_missing(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path)
    paperless = FakePaperless(tags_error="Der Tag „paperless-gpt“ existiert nicht.")
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    batch = store.load(sid)
    assert all(d.status == DocStatus.FAILED and "paperless-gpt" in str(d.message) for d in batch.documents)
    assert paperless.uploaded == []


def test_retry_after_upload_error(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path)
    paperless = FakePaperless()
    paperless.upload_error = {1}
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    assert [d.status for d in store.load(sid).documents] == [DocStatus.FAILED, DocStatus.IMPORTED]

    jobs.retry_document(store, sid, 1)
    assert store.load(sid).documents[0].status == DocStatus.WAITING
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    batch = store.load(sid)
    assert batch.status == BatchStatus.IMPORTED
    assert len(paperless.uploaded) == 2  # nothing uploaded twice

    with pytest.raises(ValueError):
        jobs.retry_document(store, sid, 1)


def test_timeout_and_checking_again(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path)
    paperless = FakePaperless(states={"task-001": [TaskState(complete=False)]})
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None, timeout_s=-1.0)
    first_item = store.load(sid).documents[0]
    assert first_item.status == DocStatus.FAILED and first_item.task_id == "task-001"

    # Paperless has finished in the meantime: "Try again" only checks the state and does not upload again
    paperless.states["task-001"] = [TaskState(True, True, 1201)]
    jobs.retry_document(store, sid, 1)
    assert store.load(sid).documents[0].status == DocStatus.RUNNING
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    assert store.load(sid).status == BatchStatus.IMPORTED
    assert len(paperless.uploaded) == 2


def test_retry_after_error_in_paperless(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = in_import(store, settings, tmp_path)
    full = TaskState(True, False, None, "[Errno 28] No space left on device: '/tmp/paperless/tmpcg13l6mo'")
    paperless = FakePaperless(states={"task-002": [full]})
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    second_item = store.load(sid).documents[1]
    assert second_item.status == DocStatus.FAILED and "No space left" in str(second_item.message)
    assert second_item.task_id == ""  # the failed task is not queried again
    assert not store.document(sid, 2).exists()  # the next attempt recreates the file

    # The disk is free again: "Try again" uploads the same document once more
    del paperless.states["task-002"]
    jobs.retry_document(store, sid, 2)
    assert store.load(sid).documents[1].status == DocStatus.WAITING
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    batch = store.load(sid)
    assert batch.status == BatchStatus.IMPORTED
    assert [h[0][-7:-4] for h in paperless.uploaded] == ["001", "002", "002"]
    assert [h[3] for h in paperless.uploaded][1:] == [[4, 5], [4, 5]]


def test_unexpected_error_hits_only_one_document(store: Store, settings: Settings, tmp_path: Path, monkeypatch) -> None:
    sid = in_import(store, settings, tmp_path)
    real = jobs.pdf_ops.create_document
    attempts: list[int] = []

    def first_fails(source, pages, dest):
        attempts.append(len(attempts) + 1)
        if len(attempts) == 1:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"%PDF-1.7 halb")
            raise RuntimeError("pikepdf kaputt")
        real(source, pages, dest)

    monkeypatch.setattr(jobs.pdf_ops, "create_document", first_fails)
    paperless = FakePaperless()
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)

    batch = store.load(sid)
    first_item, second_item = batch.documents
    assert first_item.status == DocStatus.FAILED and "unerwarteter Fehler" in str(first_item.message)
    assert second_item.status == DocStatus.IMPORTED  # the second document went through anyway
    assert batch.status == BatchStatus.IMPORTING
    assert not store.document(sid, 1).exists()

    jobs.retry_document(store, sid, 1)
    jobs.import_batch(store, settings, sid, paperless, wait_for=lambda s: None)
    assert store.load(sid).status == BatchStatus.IMPORTED
    assert [h[3] for h in paperless.uploaded] == [[4, 5], [1, 3]]


def test_paperless_is_queried_without_the_batch_lock(store: Store, settings: Settings, tmp_path: Path) -> None:
    # Uploading and polling may take time: other calls for the batch should not have to wait meanwhile
    sid = in_import(store, settings, tmp_path)
    free: list[bool] = []

    def lock_free() -> bool:
        # Try from another thread; an RLock can only be released where it was acquired
        result: list[bool] = []

        def attempts() -> None:
            lock = store._lock(sid)
            result.append(lock.acquire(timeout=0.5))
            if result[0]:
                lock.release()

        worker_thread = threading.Thread(target=attempts)
        worker_thread.start()
        worker_thread.join()
        return result[0]

    class Observer(FakePaperless):
        def upload_pdf(self, *args):
            free.append(lock_free())
            return super().upload_pdf(*args)

        def task(self, task_id: str) -> TaskState:
            free.append(lock_free())
            return super().task(task_id)

        def note(self, *args) -> None:
            free.append(lock_free())
            super().note(*args)

    jobs.import_batch(store, settings, sid, Observer(), wait_for=lambda s: None)
    assert store.load(sid).status == BatchStatus.IMPORTED
    assert len(free) == 6 and all(free)


def test_cleanup_after_retention(store: Store, settings: Settings, tmp_path: Path) -> None:
    old = in_import(store, settings, tmp_path)
    new = store.create("Frisch", "single", True)
    pending = store.create("Offen", "single", True)
    now = datetime.now().astimezone()
    for sid, days in ((old, 31), (new.id, 2)):
        with store.edit(sid) as batch:
            batch.status = BatchStatus.IMPORTED
            batch.imported_at = now - timedelta(days=days)

    assert jobs.clean_up(store, settings, now) == 1
    assert {s.id for s in store.all()} == {new.id, pending.id}
    assert jobs.clean_up(store, settings, now, immediately=True) == 1
    assert {s.id for s in store.all()} == {pending.id}


# --- AI sort ---------------------------------------------------------------


def separated(store: Store, settings: Settings, tmp_path: Path) -> str:
    """Batch in review: pages 1 to 6, blank pages 2 and 6, documents [1, 3] and [4, 5] with titles."""
    sid = prepared(store, settings, tmp_path)
    replies = [
        verdict(1, doc_start=True),
        verdict(2),
        verdict(3, doc_start=True, confidence="medium", reason="Neuer Absender"),
        verdict(4),
    ]
    jobs.analyze_batch(store, settings, sid, factory(lambda positions: replies))
    return sid


def sorter_factory(
    header: dict[int, str] | None = None, sequence: list[int] | None = None, reasons=None, error="", details=None
):
    """Fake sorter: the candidates are upright except the positions in `upside_down`; `sequence` is the new
    order as page numbers (position + 1), `details` the printed page numbering per position."""
    calls: list[str] = []
    sheets: list[dict[int, int]] = []

    def build(image_for, sheet_per_position, language="de"):
        sheets.append(sheet_per_position)

        def read(positions: list[int], extra: dict[int, int]) -> tuple[ProfileResult, Usage]:
            calls.append("read")
            if error:
                raise AiError(error)
            assert all(image_for(p, extra.get(p, 0))[:2] == b"\xff\xd8" for p in positions)
            direction = {p: "top" if p in extra else (header or {}).get(p, "top") for p in positions}
            pages = [profile(p + 1, direction[p], page_label=(details or {}).get(p, "")) for p in positions]
            return ProfileResult(pages=pages), Usage(10_000, 1_000)

        def arrange(profiles: list[PageProfile]) -> tuple[Ordering, Usage]:
            calls.append("arrange")
            pages = sequence or [b.page for b in profiles]
            moves = [Move(page=s, reason=g) for s, g in (reasons or {}).items()]
            return Ordering(pages=pages, moves=moves), Usage(10_000, 1_000)

        return read, arrange

    build.calls = calls
    build.sheets = sheets
    return build


def test_sort_orders_rotates_and_splits_again(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    jobs.begin_sort(store, sid)
    assert store.load(sid).status == BatchStatus.ANALYZING and store.load(sid).sort.running

    # Candidates are the pages 1, 3, 4, 5 (positions 0 to 3). Page 3 belongs before page 1, page 4 is upside down.
    sorter = sorter_factory(
        header={2: "bottom"}, sequence=[2, 1, 3, 4], reasons={2: "Rückseite lag vor der Vorderseite"}
    )
    asked: list[list[int]] = []

    def replies(positions: list[int]):
        asked.append(positions)
        return [
            verdict(1, doc_start=True),
            verdict(2, reason="Seite 2 von 2"),
            verdict(3, doc_start=True, reason="Neuer Kopf"),
            verdict(4),
        ]

    jobs.sort_batch(store, settings, sid, sorter, factory(replies))
    batch = store.load(sid)
    assert sorter.calls == ["read", "read", "arrange"]  # all pages, the rotated one once more, then the order
    assert sorter.sheets == [{}]  # two passes: which pages form a sheet is not certain
    assert batch.status == BatchStatus.REVIEW
    # The blank pages 2 and 6 stay behind the pages they were behind
    assert [s.id for s in batch.pages] == [3, 1, 2, 4, 5, 6]
    assert {s.id: s.rotation for s in batch.pages if s.rotation} == {4: 180}
    state = batch.sort
    assert not state.running and not state.error and not state.unchanged
    assert [(u.id, u.reason) for u in state.moved] == [(3, "Rückseite lag vor der Vorderseite")]
    assert [(g.id, g.degrees) for g in state.rotated] == [(4, 180)]
    assert state.cost_usd == pytest.approx(0.09)  # three requests with 10k input and 1k output tokens each
    # After that the AI has suggested the split points on the new order
    assert asked == [[0, 1, 2, 3]]
    assert [s.id for s in batch.pages if s.doc_start] == [3, 4]
    assert batch.suggestion == batch.pages
    # The state before is saved
    assert state.before == before.pages and state.before_suggestion == before.suggestion
    month = datetime.now().strftime("%Y-%m")
    assert store.costs()[month]["analyses"] == 3  # first analysis, sort, analysis afterwards


def test_sort_names_the_sheets_of_the_duplex_scanner(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    with store.edit(sid) as batch:
        batch.source = "inbox"
    jobs.begin_sort(store, sid)
    sorter = sorter_factory()
    jobs.sort_batch(store, settings, sid, sorter, factory(lambda p: []))
    # Candidates 1, 3, 4, 5: pages 3 and 4 of the file are front and back side of sheet 2
    assert sorter.sheets == [{0: 1, 1: 2, 2: 2, 3: 3}]


def test_sort_reverses_a_backward_batch(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    with store.edit(sid) as batch:
        batch.source = "inbox"
    jobs.begin_sort(store, sid)
    # Candidates 1, 3, 4, 5 carry the page numbers 5, 4, 3, 2: the batch lies backward. The AI changes nothing
    # about the order it receives.
    sorter = sorter_factory(details={0: "- 5 -", 1: "- 4 -", 2: "- 3 -", 3: "- 2 -"})
    jobs.sort_batch(store, settings, sid, sorter, factory(lambda p: [verdict(n) for n in (1, 2, 3, 4)]))
    batch = store.load(sid)
    # The blank pages 2 and 6 stay behind the pages they were behind
    assert [s.id for s in batch.pages] == [5, 6, 4, 3, 1, 2]
    assert not batch.sort.unchanged
    assert {str(u.reason) for u in batch.sort.moved} == {"Abschnitt lag rückwärts im Stapel"}
    assert len(batch.sort.moved) == 3  # one of the four pages counts as having stayed in place


def test_undo_sort_restores_everything(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    with pytest.raises(ValueError, match="keine Sortierung"):
        jobs.undo_sort(store, sid)

    jobs.begin_sort(store, sid)
    with pytest.raises(ValueError, match="nur während der Prüfung"):
        jobs.undo_sort(store, sid)
    sorter = sorter_factory(header={0: "left"}, sequence=[4, 1, 2, 3])
    jobs.sort_batch(store, settings, sid, sorter, factory(lambda p: [verdict(n) for n in (1, 2, 3, 4)]))
    assert [s.id for s in store.load(sid).pages] == [5, 6, 1, 2, 3, 4]

    jobs.undo_sort(store, sid)
    batch = store.load(sid)
    assert batch.pages == before.pages and batch.suggestion == before.suggestion
    assert batch.ai.model_dump(exclude={"cost_usd"}) == before.ai.model_dump(exclude={"cost_usd"})
    assert [s.title for s in batch.pages if s.doc_start] == ["Dok 1", "Dok 3"]
    # What sort and analysis afterwards have cost stays recorded on the batch; there is nothing left to undo
    assert batch.sort.cost_usd == pytest.approx(0.12) and not batch.sort.before
    with pytest.raises(ValueError, match="keine Sortierung"):
        jobs.undo_sort(store, sid)


def test_sort_without_change_keeps_the_split_points(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    jobs.begin_sort(store, sid)

    def no_analysis(image_for, language="de"):
        raise AssertionError("Ohne Änderung wird nicht neu getrennt")

    jobs.sort_batch(store, settings, sid, sorter_factory(), no_analysis)
    batch = store.load(sid)
    assert batch.status == BatchStatus.REVIEW
    assert batch.pages == before.pages and batch.ai == before.ai
    state = batch.sort
    assert state.unchanged and not state.error and not state.before and not state.moved
    assert state.cost_usd == pytest.approx(0.06)


@pytest.mark.parametrize("without_key", [False, True])
def test_sort_error_leaves_the_batch_unchanged(
    store: Store, settings: Settings, tmp_path: Path, without_key: bool
) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    jobs.begin_sort(store, sid)
    if without_key:
        settings = replace(settings, anthropic_api_key="")
    sorter = sorter_factory(error="Die Anthropic-API ist nicht erreichbar.")
    jobs.sort_batch(store, settings, sid, sorter, factory(lambda p: []))
    batch = store.load(sid)
    assert batch.status == BatchStatus.REVIEW
    assert batch.pages == before.pages and batch.ai == before.ai
    state = batch.sort
    assert not state.running and not state.unchanged and not state.before
    assert ("kein Schlüssel hinterlegt" if without_key else "nicht erreichbar") in str(state.error)
    assert sorter.calls == ([] if without_key else ["read"])


def test_sort_invalid_order_is_an_error(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    jobs.begin_sort(store, sid)
    jobs.sort_batch(store, settings, sid, sorter_factory(sequence=[1, 1, 2, 3]), factory(lambda p: []))
    batch = store.load(sid)
    assert [s.id for s in batch.pages] == [1, 2, 3, 4, 5, 6]
    assert "fehlen oder doppelt" in str(batch.sort.error)


def test_sort_only_runs_if_scheduled(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    sorter = sorter_factory(sequence=[2, 1, 3, 4])
    jobs.sort_batch(store, settings, sid, sorter, factory(lambda p: []))
    assert sorter.calls == [] and store.load(sid).sort is None
    with pytest.raises(ValueError, match="nur während der Prüfung"):
        with store.edit(sid) as batch:
            batch.status = BatchStatus.IMPORTING
        jobs.begin_sort(store, sid)


def test_restart_resumes_an_interrupted_sort(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    jobs.begin_sort(store, sid)
    sorter = sorter_factory(sequence=[2, 1, 3, 4])
    worker = jobs.Worker(
        settings, store, asker_factory=factory(lambda p: [verdict(n) for n in (1, 2, 3, 4)]), sorter_factory=sorter
    )
    worker.start()
    try:
        end = time.monotonic() + 10
        while store.load(sid).status != BatchStatus.REVIEW and time.monotonic() < end:
            time.sleep(0.05)
    finally:
        worker.stop()
    batch = store.load(sid)
    assert batch.status == BatchStatus.REVIEW
    assert [s.id for s in batch.pages] == [3, 1, 2, 4, 5, 6] and batch.sort.before


# --- AI sort of a range ------------------------------------------------------


def test_range_of_checks_the_bounds(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = store.load(separated(store, settings, tmp_path))
    assert jobs.range_of(batch, None, None) == []
    assert jobs.range_of(batch, 3, 5) == [3, 4, 5]
    assert jobs.range_of(batch, 5, 3) == [3, 4, 5]  # the order of the two ends does not matter
    assert jobs.range_of(batch, 1, 6) == []  # all pages: the whole batch
    with pytest.raises(ValueError, match="passt nicht"):
        jobs.range_of(batch, 3, 99)
    with pytest.raises(ValueError, match="passt nicht"):
        jobs.range_of(batch, 3, None)
    with pytest.raises(ValueError, match="mindestens zwei Seiten"):
        jobs.range_of(batch, 1, 2)  # page 2 is a blank page


def test_sorting_a_range_leaves_the_rest_as_it_is(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    jobs.begin_sort(store, sid, from_page=4, to_page=6)
    assert store.load(sid).sort.page_range == [4, 5, 6]

    # Candidates are only the pages 4 and 5 (positions 0 and 1): page 5 belongs before page 4, page 4 is upside down
    sorter = sorter_factory(header={0: "bottom"}, sequence=[2, 1], reasons={2: "Seitenzählung 1 von 2"})
    asked: list[list[int]] = []

    def replies(positions: list[int]):
        asked.append(positions)
        # Position 0 is page 3, the page before the range: only context, its verdict does not count
        return [
            verdict(1, doc_start=True),
            verdict(2, doc_start=True, confidence="medium", reason="Neuer Kopf"),
            verdict(3),
        ]

    jobs.sort_batch(store, settings, sid, sorter, factory(replies))
    batch = store.load(sid)
    assert batch.status == BatchStatus.REVIEW
    # The range stays in its slots, the blank page 6 behind page 5
    assert [s.id for s in batch.pages] == [1, 2, 3, 5, 6, 4]
    assert batch.pages[:3] == before.pages[:3]  # outside: split points, titles, AI hints unchanged
    assert batch.ai == before.ai  # the last full analysis stays
    by_id = {s.id: s for s in batch.pages}
    assert by_id[4].rotation == 180 and not by_id[4].doc_start
    assert (by_id[5].doc_start, by_id[5].title, by_id[5].ai.confidence) == (True, "Dok 2", "medium")
    assert asked == [[0, 1, 2]]
    state = batch.sort
    assert [(u.id, u.reason) for u in state.moved] == [(5, "Seitenzählung 1 von 2")]
    assert [(g.id, g.degrees) for g in state.rotated] == [(4, 180)]
    assert not state.analysis_pending and not state.split_error and not state.running
    # Read, read again, order and the analysis of the range: four requests
    assert state.cost_usd == pytest.approx(0.12)
    assert batch.suggestion == batch.pages

    jobs.undo_sort(store, sid)
    batch = store.load(sid)
    assert batch.pages == before.pages and batch.suggestion == before.suggestion and batch.ai == before.ai
    assert batch.sort.cost_usd == pytest.approx(0.12)  # the analysis of the range is not counted twice


def test_range_at_the_batch_start_needs_no_page_before(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    jobs.begin_sort(store, sid, from_page=1, to_page=4)
    asked: list[list[int]] = []

    def replies(positions: list[int]):
        asked.append(positions)
        return [verdict(1), verdict(2), verdict(3, doc_start=True)]

    # Candidates are the pages 1, 3, 4: page 3 moves to the front
    jobs.sort_batch(store, settings, sid, sorter_factory(sequence=[2, 1, 3]), factory(replies))
    batch = store.load(sid)
    assert [s.id for s in batch.pages] == [3, 1, 2, 4, 5, 6]
    assert asked == [[0, 1, 2]]
    # The first page of the batch always starts a document; page 5 behind it now belongs to the document from page 4
    assert [s.id for s in batch.pages if s.doc_start] == [3, 4]


def test_range_without_split_suggestions_if_the_analysis_fails(
    store: Store, settings: Settings, tmp_path: Path
) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    jobs.begin_sort(store, sid, from_page=3, to_page=5)

    def broken(image_for, language="de"):
        def question(positions: list[int]):
            raise AiError("Die Anthropic-API ist nicht erreichbar.")

        return question

    # Candidates are the pages 3, 4, 5
    jobs.sort_batch(store, settings, sid, sorter_factory(sequence=[3, 1, 2]), broken)
    batch = store.load(sid)
    assert batch.status == BatchStatus.REVIEW
    assert [s.id for s in batch.pages] == [1, 2, 5, 3, 4, 6]
    state = batch.sort
    assert "nicht erreichbar" in str(state.split_error) and not state.error and not state.analysis_pending
    assert state.before  # the sort stands and can be undone
    assert batch.ai == before.ai
    assert [s.id for s in batch.pages if s.doc_start] == [1]  # there are no split points left in the range


def test_interrupted_analysis_of_a_range_stays_in_the_range(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    jobs.begin_sort(store, sid, from_page=4, to_page=6)
    jobs.sort_batch(store, settings, sid, sorter_factory(sequence=[2, 1]), factory(lambda p: [verdict(n) for n in p]))
    # As if the service had restarted during the analysis of the range: the worker schedules an analysis
    with store.edit(sid) as batch:
        batch.status = BatchStatus.ANALYZING
        batch.sort.analysis_pending = True
    asked: list[list[int]] = []

    def replies(positions: list[int]):
        asked.append(positions)
        return [verdict(1), verdict(2, doc_start=True), verdict(3)]

    jobs.analyze_batch(store, settings, sid, factory(replies))
    batch = store.load(sid)
    assert asked == [[0, 1, 2]]  # page 3 before it and the two pages of the range, not the whole batch
    assert [(s.id, s.title) for s in batch.pages if s.doc_start] == [(1, "Dok 1"), (5, "Dok 2")]
    assert not batch.sort.analysis_pending

    # An analysis the user starts afterwards judges the whole batch again
    jobs.analyze_batch(store, settings, sid, factory(lambda p: [verdict(n + 1) for n in p]))
    assert [s.id for s in store.load(sid).pages if s.doc_start] == [1]


# --- Dividing a batch ----------------------------------------------------------


def test_part_name() -> None:
    assert part_name("Ordner Test", {"Ordner Test"}) == "Ordner Test (Teil 2)"
    assert part_name("Ordner Test (Teil 2)", {"Ordner Test", "Ordner Test (Teil 2)"}) == "Ordner Test (Teil 3)"
    assert part_name("Ordner Test", {"Ordner Test", "Ordner Test (Teil 2)"}) == "Ordner Test (Teil 3)"
    long_name = part_name("x" * NAME_MAX, set())
    assert len(long_name) == NAME_MAX and long_name.endswith(" (Teil 2)")


def test_divide_batch(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    before = store.load(sid)
    occupied = store.used_bytes()

    new = jobs.divide_batch(store, sid, before_page=4)
    old = store.load(sid)
    assert new == store.load(new.id)
    assert (new.name, new.status) == ("Ordner Test (Teil 2)", BatchStatus.REVIEW)
    assert (new.mode, new.source) == ("two_pass", "upload")
    # Both parts keep their pages as they were: split points, titles, AI hints, deletion marks
    assert old.pages == before.pages[:3] and new.pages == before.pages[3:]
    assert old.suggestion == before.suggestion[:3] and new.suggestion == before.suggestion[3:]
    assert (new.pages[0].doc_start, new.pages[0].title) == (True, "Dok 3")
    assert (old.blank_detected, new.blank_detected) == (1, 1)
    # What the AI has cost stays with the old batch
    assert old.ai == before.ai and new.ai.cost_usd == 0 and new.ai.finished
    assert new.created < old.created
    assert [s.id for s in store.all()] == [sid, new.id]  # the part appears directly below its origin

    # Images of the divided-off pages have moved, both share merged.pdf without using disk space twice
    for kind in ("thumb", "large"):
        assert store.image(sid, 3, kind).is_file() and not store.image(new.id, 3, kind).exists()
        assert store.image(new.id, 4, kind).is_file() and not store.image(sid, 4, kind).exists()
    assert store.merged(new.id).samefile(store.merged(sid))
    assert idents(store.merged(new.id)) == [1, 2, 3, 4, 5, 6]
    assert store.used_bytes() < occupied + 20_000  # only the second state.json is added
    assert not list(store.tmp_dir.iterdir())

    # The new batch can be imported on its own: the pages keep their numbers in merged.pdf
    with store.edit(new.id) as batch:
        batch.documents = build_documents(batch.pages)
        batch.status = BatchStatus.IMPORTING
    paperless = FakePaperless()
    jobs.import_batch(store, settings, new.id, paperless, wait_for=lambda s: None)
    assert [(title, pages) for _, title, _, pages in paperless.uploaded] == [("Dok 3", [4, 5])]
    # Deleting one part leaves the other its file
    store.delete(new.id)
    assert idents(store.merged(sid)) == [1, 2, 3, 4, 5, 6]


def test_divide_in_the_middle_of_a_document_and_once_more(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    second_batch = jobs.divide_batch(store, sid, before_page=5)
    # Page 5 continued the document from page 4: in the new batch it starts a document without a title
    assert [(s.id, s.doc_start, s.title) for s in second_batch.pages] == [(5, True, ""), (6, False, "")]
    assert [s.id for s in store.load(sid).pages] == [1, 2, 3, 4]
    third_batch = jobs.divide_batch(store, sid, before_page=3)
    assert third_batch.name == "Ordner Test (Teil 3)"
    assert [s.id for s in third_batch.pages] == [3, 4] and [s.id for s in store.load(sid).pages] == [1, 2]


def test_dividing_only_works_in_review_and_not_before_the_first_page(
    store: Store, settings: Settings, tmp_path: Path
) -> None:
    sid = separated(store, settings, tmp_path)
    with pytest.raises(ValueError, match="ersten Seite"):
        jobs.divide_batch(store, sid, before_page=1)
    with pytest.raises(ValueError, match="gehört nicht"):
        jobs.divide_batch(store, sid, before_page=99)
    with store.edit(sid) as batch:
        batch.status = BatchStatus.ANALYZING
    with pytest.raises(ValueError, match="nur während der Prüfung"):
        jobs.divide_batch(store, sid, before_page=4)
    assert len(store.all()) == 1 and len(store.load(sid).pages) == 6


def test_after_dividing_a_sort_can_no_longer_be_undone(store: Store, settings: Settings, tmp_path: Path) -> None:
    sid = separated(store, settings, tmp_path)
    jobs.begin_sort(store, sid)
    analysis = factory(lambda p: [verdict(n + 1) for n in p])
    jobs.sort_batch(store, settings, sid, sorter_factory(sequence=[2, 1, 3, 4]), analysis)
    costs = store.load(sid).sort.cost_usd
    assert store.load(sid).sort.before

    new = jobs.divide_batch(store, sid, before_page=4)
    old = store.load(sid)
    assert new.sort is None
    assert not old.sort.before and not old.sort.moved and old.sort.cost_usd == costs
    with pytest.raises(ValueError, match="keine Sortierung"):
        jobs.undo_sort(store, sid)


def test_orphaned_batch_directories_disappear_on_start(store: Store, settings: Settings) -> None:
    # This is what remains when a thread still saves an image after the deletion
    orphaned = store.batches_dir / "0123456789ab"
    (orphaned / "large").mkdir(parents=True)
    (orphaned / "large" / "0001.jpg").write_bytes(b"jpeg")
    foreign = store.batches_dir / "notes"
    foreign.mkdir()
    alive = store.create("Bleibt", "single", True)

    Store(settings.data_dir)
    assert not orphaned.exists()
    assert foreign.is_dir()  # not a batch directory: do not touch
    assert store.load(alive.id).name == "Bleibt"
