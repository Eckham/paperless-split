from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import jobs, llm
from app.config import Settings
from app.llm import AiError
from app.main import create_app
from app.messages import M
from app.models import BatchStatus, Bundle, DocStatus
from app.store import Store
from tests.conftest import SCANNER_URL, FakeDevice, make_pdf, scan_jpeg, weak_evidence
from tests.test_jobs import factory, sorter_factory

HEADERS = {"X-Requested-With": "paperless-split", "Origin": "https://split.example.org"}


class FakeWorker:
    """Remembers the jobs instead of starting threads."""

    def __init__(self, device: FakeDevice | None = None) -> None:
        self.scan_jobs: list[tuple[str, str]] = []
        self.device = device or FakeDevice()
        self.scan_taken: str | None = None

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def schedule_preparation(self, batch_id: str) -> None:
        self.scan_jobs.append(("preparation", batch_id))

    def schedule_analysis(self, batch_id: str) -> None:
        self.scan_jobs.append(("analysis", batch_id))

    def schedule_sort(self, batch_id: str) -> None:
        self.scan_jobs.append(("sort", batch_id))

    def schedule_import(self, batch_id: str) -> None:
        self.scan_jobs.append(("import", batch_id))

    def schedule_scan(self, batch_id: str) -> bool:
        if self.scan_taken is not None:
            return False
        self.scan_taken = batch_id
        self.scan_jobs.append(("scan", batch_id))
        return True

    def scan_batch(self) -> str | None:
        return self.scan_taken

    def scanner(self):
        return self.device.client()


@pytest.fixture
def environment(settings: Settings):
    # Without credentials: /api/status must not open a connection in the test
    settings = replace(settings, paperless_api_token="", anthropic_api_key="", scanner_url=SCANNER_URL)
    worker = FakeWorker()
    with TestClient(create_app(settings, worker)) as client:
        yield client, worker, Store(settings.data_dir), settings


def upload_pdf(client: TestClient, tmp_path: Path, front: list[int], back: list[int], **fields):
    v, h = make_pdf(tmp_path / "vorn.pdf", front), make_pdf(tmp_path / "hinten.pdf", back)
    with open(v, "rb") as fv, open(h, "rb") as fh:
        return client.post(
            "/api/batches",
            headers=HEADERS,
            data={"name": "  Ordner   Versicherungen 2019 ", "mode": "two_pass", **fields},
            files={
                "front": ("Vorderseiten.pdf", fv, "application/pdf"),
                "back": ("Rückseiten.pdf", fh, "application/pdf"),
            },
        )


def in_review(environment, tmp_path: Path) -> str:
    client, _, store, settings = environment
    sid = upload_pdf(client, tmp_path, [1, 3, 5], [6, 4, 2]).json()["id"]
    jobs.prepare(store, settings, sid)
    with store.edit(sid) as batch:
        batch.status = BatchStatus.REVIEW
    return sid


def test_health(environment) -> None:
    assert environment[0].get("/api/health").json() == {"status": "ok"}


def test_writes_only_with_guard_header_and_known_origin(environment) -> None:
    client = environment[0]
    assert client.post("/api/cleanup").status_code == 403
    assert (
        client.post("/api/cleanup", headers={"X-Requested-With": "x", "Origin": "https://boese.example"}).status_code
        == 403
    )
    assert client.post("/api/cleanup", headers=HEADERS).status_code == 200
    # Without an Origin (e.g. curl in the container) the guard header is enough
    assert client.post("/api/cleanup", headers={"X-Requested-With": "x"}).status_code == 200


def test_upload_creates_batch_and_schedules_preparation(environment, tmp_path: Path) -> None:
    client, worker, store, _ = environment
    reply = upload_pdf(client, tmp_path, [1, 3], [4, 2])
    assert reply.status_code == 201
    data = reply.json()
    assert data["name"] == "Ordner Versicherungen 2019"
    assert (data["status"], data["pages_total"]) == ("preparing", 4)
    assert worker.scan_jobs == [("preparation", data["id"])]
    assert sorted(p.name for p in store.input_dir(data["id"]).iterdir()) == ["000.pdf", "001.pdf"]
    assert list(store.tmp_dir.iterdir()) == []
    assert [s["id"] for s in client.get("/api/batches").json()] == [data["id"]]


def test_upload_with_unequal_page_count(environment, tmp_path: Path) -> None:
    client, worker, store, _ = environment
    reply = upload_pdf(client, tmp_path, [1, 3, 5], [4, 2])
    assert reply.status_code == 422
    assert "Vorderseiten: 3 Seiten, Rückseiten: 2 Seiten" in reply.json()["detail"]
    assert worker.scan_jobs == [] and store.all() == [] and list(store.tmp_dir.iterdir()) == []


def test_upload_without_pdf_names_the_file(environment, tmp_path: Path) -> None:
    client = environment[0]
    reply = client.post(
        "/api/batches",
        headers=HEADERS,
        data={"name": "x", "mode": "single"},
        files=[("files", ("Urlaub.jpg", b"JFIF kein pdf", "image/jpeg"))],
    )
    assert reply.status_code == 422
    assert "Urlaub.jpg" in reply.json()["detail"]


def test_upload_single_several_files_by_name(environment, tmp_path: Path) -> None:
    client, _, store, settings = environment
    b, a = make_pdf(tmp_path / "b.pdf", [3]), make_pdf(tmp_path / "a.pdf", [1, 2])
    with open(b, "rb") as fb, open(a, "rb") as fa:
        reply = client.post(
            "/api/batches",
            headers=HEADERS,
            data={"name": "Einseitig", "mode": "single"},
            files=[
                ("files", ("scan-2.pdf", fb, "application/pdf")),
                ("files", ("scan-1.pdf", fa, "application/pdf")),
            ],
        )
    assert reply.status_code == 201
    sid = reply.json()["id"]
    jobs.prepare(store, settings, sid)
    assert [s.id for s in store.load(sid).pages] == [1, 2, 3]
    from tests.conftest import idents

    assert idents(store.merged(sid)) == [1, 2, 3]


def test_upload_above_the_page_limit(environment, tmp_path: Path) -> None:
    settings = environment[3]
    with TestClient(create_app(replace(settings, max_pages=3), FakeWorker())) as small:
        reply = upload_pdf(small, tmp_path, [1, 3], [4, 2])
    assert reply.status_code == 422 and "höchstens 3" in reply.json()["detail"]


def test_read_batch_images_and_delete(environment, tmp_path: Path) -> None:
    client = environment[0]
    sid = in_review(environment, tmp_path)
    data = client.get(f"/api/batches/{sid}").json()
    assert len(data["pages"]) == 6
    assert data["metrics"]["documents"] == 1
    image = client.get(f"/api/batches/{sid}/pages/1/thumb")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/batches/{sid}/pages/99/thumb").status_code == 404
    assert client.get(f"/api/batches/{sid}/pages/1/original").status_code == 404
    assert client.delete(f"/api/batches/{sid}", headers=HEADERS).status_code == 204
    assert client.get(f"/api/batches/{sid}").status_code == 404


def test_delete_during_import(environment, tmp_path: Path) -> None:
    client, _, store, _ = environment
    sid = in_review(environment, tmp_path)
    assert client.post(f"/api/batches/{sid}/import", headers=HEADERS, json={"tag_mode": "manual"}).status_code == 202

    reply = client.delete(f"/api/batches/{sid}", headers=HEADERS)
    assert reply.status_code == 409 and "übergeben" in reply.json()["detail"]

    # Only failed documents left: the user may give up and delete
    with store.edit(sid) as batch:
        for doc in batch.documents:
            doc.status = DocStatus.FAILED
    assert client.delete(f"/api/batches/{sid}", headers=HEADERS).status_code == 204


@pytest.mark.parametrize("batch_id", ["gibtesnicht12", "..%2F..%2Fetc", "0123456789ab"])
def test_unknown_batch(environment, batch_id: str) -> None:
    assert environment[0].get(f"/api/batches/{batch_id}").status_code == 404


def test_save_review(environment, tmp_path: Path) -> None:
    client, _, store, _ = environment
    sid = in_review(environment, tmp_path)
    pages = [{"id": i} for i in range(1, 7)]
    pages[2].update(doc_start=True, title="Zweites Dokument")
    pages[5].update(removed=True, removed_reason="blank")
    reply = client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": pages})
    assert reply.status_code == 200
    assert (reply.json()["documents"], reply.json()["deleted"]) == (2, 1)
    assert store.load(sid).pages[2].title == "Zweites Dokument"

    wrong = client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": pages[:3]})
    assert wrong.status_code == 422
    invalid = client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": [{"id": 1, "rotation": 45}]})
    assert invalid.status_code == 422


def test_restart_analysis(environment, tmp_path: Path) -> None:
    client, worker, store, _ = environment
    sid = in_review(environment, tmp_path)
    assert client.post(f"/api/batches/{sid}/analyze", headers=HEADERS).status_code == 202
    assert worker.scan_jobs[-1] == ("analysis", sid)
    assert store.load(sid).status == BatchStatus.ANALYZING
    # During the analysis nothing can be saved or imported
    assert client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": []}).status_code == 409
    assert client.post(f"/api/batches/{sid}/import", headers=HEADERS, json={"tag_mode": "none"}).status_code == 409


def test_start_and_undo_sort(environment, tmp_path: Path) -> None:
    client, worker, store, settings = environment
    sid = in_review(environment, tmp_path)
    # Without a sort there is nothing to undo
    assert client.post(f"/api/batches/{sid}/sort/undo", headers=HEADERS).status_code == 409

    reply = client.post(f"/api/batches/{sid}/sort", headers=HEADERS)
    assert reply.status_code == 202
    assert (reply.json()["status"], reply.json()["sort_running"]) == ("analyzing", True)
    assert worker.scan_jobs[-1] == ("sort", sid)
    batch = store.load(sid)
    assert batch.progress.step == "sorting" and len(batch.sort.before) == 6
    # During the sort nothing can be saved, nothing undone and no second sort started
    assert client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": []}).status_code == 409
    assert client.post(f"/api/batches/{sid}/sort", headers=HEADERS).status_code == 409
    assert client.post(f"/api/batches/{sid}/sort/undo", headers=HEADERS).status_code == 409

    # The job runs (here by hand, with fakes): no page is blank, page 3 moves to the front
    sorter = sorter_factory(sequence=[3, 1, 2, 4, 5, 6], reasons={3: "Seitenzählung 1 von 2"})
    jobs.sort_batch(store, replace(settings, anthropic_api_key="sk-test"), sid, sorter, factory(lambda p: []))
    data = client.get(f"/api/batches/{sid}").json()
    assert data["status"] == "review" and not data["metrics"]["sort_running"]
    assert [s["id"] for s in data["pages"]] == [3, 1, 2, 4, 5, 6]
    assert data["sort"]["moved"] == [{"id": 3, "reason": "Seitenzählung 1 von 2"}]
    assert data["metrics"]["ai_cost_usd"] == pytest.approx(0.06)  # the analysis afterwards failed

    revert = client.post(f"/api/batches/{sid}/sort/undo", headers=HEADERS)
    assert revert.status_code == 200
    assert [s["id"] for s in revert.json()["pages"]] == [1, 2, 3, 4, 5, 6]
    assert revert.json()["sort"]["before"] == []


def test_sort_of_a_range(environment, tmp_path: Path) -> None:
    client, worker, store, _ = environment
    sid = in_review(environment, tmp_path)
    # A range that does not fit the batch starts nothing
    reply = client.post(f"/api/batches/{sid}/sort", headers=HEADERS, json={"from_page": 2, "to_page": 99})
    assert reply.status_code == 409 and "Bereich" in reply.json()["detail"]
    assert store.load(sid).status == BatchStatus.REVIEW and store.load(sid).sort is None

    reply = client.post(f"/api/batches/{sid}/sort", headers=HEADERS, json={"from_page": 4, "to_page": 2})
    assert reply.status_code == 202
    assert worker.scan_jobs[-1] == ("sort", sid)
    assert client.get(f"/api/batches/{sid}").json()["sort"]["page_range"] == [2, 3, 4]


def test_divide_batch(environment, tmp_path: Path) -> None:
    client = environment[0]
    sid = in_review(environment, tmp_path)
    assert client.post(f"/api/batches/{sid}/divide", headers=HEADERS, json={"before_page": 1}).status_code == 409
    assert client.post(f"/api/batches/{sid}/divide", headers=HEADERS, json={}).status_code == 422
    # The confirmation first asks what dividing would yield; nothing is divided by that yet
    assert client.get(f"/api/batches/{sid}/divide?before_page=1").status_code == 409
    assert client.get(f"/api/batches/{sid}/divide?before_page=5").json() == {
        "name": "Ordner Versicherungen 2019 (Teil 2)",
        "staying": 4,
        "moving": 2,
    }
    assert len(client.get("/api/batches").json()) == 1

    reply = client.post(f"/api/batches/{sid}/divide", headers=HEADERS, json={"before_page": 5})
    assert reply.status_code == 201
    new = reply.json()["doc_start"]
    assert (new["name"], new["status"], new["pages_total"]) == ("Ordner Versicherungen 2019 (Teil 2)", "review", 2)
    assert [s["id"] for s in reply.json()["batch"]["pages"]] == [1, 2, 3, 4]
    assert [s["id"] for s in client.get("/api/batches").json()] == [sid, new["id"]]
    assert [s["id"] for s in client.get(f"/api/batches/{new['id']}").json()["pages"]] == [5, 6]
    # Only the new batch serves the images of the divided-off pages now
    assert client.get(f"/api/batches/{new['id']}/pages/5/thumb").status_code == 200
    assert client.get(f"/api/batches/{sid}/pages/5/thumb").status_code == 404
    assert client.get(f"/api/batches/{sid}/pages/4/thumb").status_code == 200


def test_message_of_a_sort_without_effect_ends_with_the_next_change(environment, tmp_path: Path) -> None:
    client, _, store, settings = environment
    sid = in_review(environment, tmp_path)
    assert client.post(f"/api/batches/{sid}/sort", headers=HEADERS).status_code == 202
    jobs.sort_batch(store, settings, sid, sorter_factory(), factory(lambda p: []))  # no API key
    assert "kein Schlüssel hinterlegt" in client.get(f"/api/batches/{sid}").json()["sort"]["error"]

    pages = [{"id": i} for i in range(1, 7)]
    assert client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": pages}).status_code == 200
    assert client.get(f"/api/batches/{sid}").json()["sort"]["error"] == ""


def test_start_import_and_retry(environment, tmp_path: Path) -> None:
    client, worker, store, _ = environment
    sid = in_review(environment, tmp_path)
    assert client.post(f"/api/batches/{sid}/import", headers=HEADERS, json={"tag_mode": "egal"}).status_code == 422
    reply = client.post(f"/api/batches/{sid}/import", headers=HEADERS, json={"tag_mode": "auto"})
    assert reply.status_code == 202
    batch = store.load(sid)
    assert (batch.status, batch.tag_mode, len(batch.documents)) == (BatchStatus.IMPORTING, "auto", 1)
    assert worker.scan_jobs[-1] == ("import", sid)

    assert client.post(f"/api/batches/{sid}/documents/1/retry", headers=HEADERS).status_code == 409  # still waiting
    with store.edit(sid) as batch:
        batch.documents[0].status = DocStatus.FAILED
    assert client.post(f"/api/batches/{sid}/documents/1/retry", headers=HEADERS).status_code == 202
    assert store.load(sid).documents[0].status == DocStatus.WAITING


def test_import_without_documents(environment, tmp_path: Path) -> None:
    client, _, store, _ = environment
    sid = in_review(environment, tmp_path)
    with store.edit(sid) as batch:
        batch.pages[0].excluded = True
    reply = client.post(f"/api/batches/{sid}/import", headers=HEADERS, json={"tag_mode": "none"})
    assert reply.status_code == 422


def test_status_without_credentials(environment) -> None:
    data = environment[0].get("/api/status").json()
    assert data["model"] == "claude-sonnet-5-5"
    assert (
        not data["connections"]["paperless"]["ok"]
        and "PAPERLESS_API_TOKEN" in data["connections"]["paperless"]["message"]
    )
    assert not data["connections"]["ai"]["ok"]
    assert "ANTHROPIC_API_KEY" in data["connections"]["ai"]["message"]
    assert (data["ai_provider"], data["ai_host"], data["ai_free"]) == ("anthropic", "", False)
    assert data["costs_month"]["usd"] == 0.0


def test_status_asks_the_configured_provider(environment, settings, store, monkeypatch) -> None:
    class Fake:
        def __init__(self, error: AiError | None = None) -> None:
            self.error = error

        def check(self) -> None:
            if self.error:
                raise self.error

    def status(provider: Fake, **changes) -> dict:
        changed = replace(settings, paperless_api_token="", **changes)
        monkeypatch.setattr(llm, "create", lambda s: provider)
        with TestClient(create_app(changed, jobs.Worker(changed, store))) as client:
            return client.get("/api/status").json()

    ollama = {"ai_provider": "ollama", "model": "bild:7b", "effort": "", "ollama_base_url": "http://ollama:11434"}
    data = status(Fake(), **ollama)
    assert data["connections"]["ai"] == {"ok": True, "message": "", "kind": ""}
    assert (data["ai_provider"], data["ai_host"], data["ai_free"], data["model"]) == (
        "ollama",
        "ollama:11434",
        True,
        "bild:7b",
    )
    assert data["ollama_num_ctx"] == 16384 and data["prices"] == [0.0, 0.0] and data["effort"] == ""

    data = status(Fake(AiError(M("ai.no_vision", model="bild:7b"))), **ollama)
    assert not data["connections"]["ai"]["ok"] and "keine Bilder lesen" in data["connections"]["ai"]["message"]
    assert data["connections"]["ai"]["kind"] == "model"
    label = M("ai.provider.ollama")
    assert status(Fake(AiError(M("ai.key_invalid", provider=label))), **ollama)["connections"]["ai"]["kind"] == "key"
    assert status(Fake(AiError(M("ai.unreachable", provider=label))), **ollama)["connections"]["ai"]["kind"] == ""

    data = status(Fake(), **(ollama | {"ollama_base_url": ""}))
    assert data["connections"]["ai"]["message"] == "Keine Adresse hinterlegt (OLLAMA_BASE_URL)."

    openai = {"ai_provider": "openai", "model": "gpt-test", "effort": "", "price_input": 0.25, "price_output": 2.0}
    data = status(Fake(), openai_api_key="sk-test", **openai)
    assert (data["ai_host"], data["ai_free"], data["ollama_num_ctx"]) == ("api.openai.com", False, None)
    data = status(Fake(), openai_base_url="http://llm.example.org:1234/v1", **openai)
    assert data["connections"]["ai"]["ok"] and data["ai_host"] == "llm.example.org:1234"
    data = status(Fake(), **openai)
    assert data["connections"]["ai"]["message"] == "Kein API-Schlüssel hinterlegt (OPENAI_API_KEY)."


def test_config_for_the_interface(environment) -> None:
    data = environment[0].get("/api/config").json()
    assert data["paperless_public_url"] == "https://paperless.example.org"
    assert data["default_tag_mode"] == "manual"
    assert "paperless_api_token" not in data and "anthropic_api_key" not in data


def test_interface_is_served(environment) -> None:
    client = environment[0]
    assert "PaperlessSplit" in client.get("/").text
    script = client.get("/js/main.js")
    assert script.status_code == 200
    # The interface is revalidated on every request, page images may stay in the browser
    assert script.headers["cache-control"] == "no-cache" and script.headers["etag"]
    unchanged = client.get("/js/main.js", headers={"If-None-Match": script.headers["etag"]})
    assert unchanged.status_code == 304
    assert "cache-control" not in client.get("/api/health").headers


def test_unknown_api_path_is_json(environment) -> None:
    reply = environment[0].get("/api/gibt-es-nicht")
    assert reply.status_code == 404 and reply.json()["detail"]


# --- Scanning --------------------------------------------------------------


def create_scan(client: TestClient, **fields) -> dict:
    reply = client.post(
        "/api/scans", headers=HEADERS, json={"name": " Ordner  Rente 2015 ", "mode": "two_pass", **fields}
    )
    assert reply.status_code == 201, reply.text
    return reply.json()


def test_scanner_state(environment) -> None:
    client, worker, _, _ = environment
    data = client.get("/api/scanner").json()
    assert data["configured"] and data["reachable"] and data["ready"]
    assert data["model"] == "HP Color LaserJet MFP M277dw" and data["feeder"] == "empty"
    worker.device.load_paper(1)
    assert client.get("/api/scanner").json()["feeder"] == "loaded"
    assert client.get("/api/config").json()["scanner"] is True
    assert client.get("/api/status").json()["scanner"]["reachable"]


def test_without_scanner_the_function_is_off(settings: Settings) -> None:
    settings = replace(settings, paperless_api_token="", anthropic_api_key="")
    with TestClient(create_app(settings, FakeWorker())) as client:
        assert client.get("/api/scanner").json() == {"configured": False}
        assert client.get("/api/config").json()["scanner"] is False
        reply = client.post("/api/scans", headers=HEADERS, json={"name": "x", "mode": "single"})
        assert reply.status_code == 409 and "SCANNER_URL" in reply.json()["detail"]


def test_create_scan_batch(environment) -> None:
    client, worker, store, _ = environment
    data = create_scan(client)
    assert (data["name"], data["status"], data["source"]) == ("Ordner Rente 2015", "scan", "scanner")
    assert (data["pages_total"], data["bundles"], data["scan_running"]) == (0, 0, False)
    batch = store.load(data["id"])
    assert (batch.scan.color, batch.scan.dpi, batch.back_reversed) == (True, 300, True)  # defaults
    assert worker.scan_jobs == []

    own_items = create_scan(client, mode="single", color=False, dpi=200, back_reversed=False)
    batch = store.load(own_items["id"])
    assert (batch.mode, batch.scan.color, batch.scan.dpi, batch.back_reversed) == ("single", False, 200, False)

    for wrong in ({"name": "   "}, {"dpi": 600}, {"mode": "drei"}):
        reply = client.post("/api/scans", headers=HEADERS, json={"name": "x", "mode": "two_pass", **wrong})
        assert reply.status_code == 422


def test_scan_start_cancel_and_limits(environment) -> None:
    client, worker, store, _ = environment
    sid = create_scan(client)["id"]
    start = f"/api/batches/{sid}/scan/start"

    assert client.post(start, headers=HEADERS, json={"side": "back"}).status_code == 409  # front sides first
    assert client.post(f"/api/batches/{sid}/scan/cancel", headers=HEADERS).status_code == 409  # nothing is running
    assert store.load(sid).scan.bundles == []  # the rejected start changed nothing

    reply = client.post(start, headers=HEADERS, json={"side": "front"})
    assert reply.status_code == 202
    run = reply.json()["scan"]["run"]
    assert run == {
        "side": "front",
        "source": "feeder",
        "running": True,
        "cancel": False,
        "outcome": "",
        "message": "",
    }
    assert reply.json()["metrics"]["scan_running"] is True
    assert worker.scan_jobs == [("scan", sid)]

    assert client.post(start, headers=HEADERS, json={"side": "front"}).status_code == 409  # already running
    assert client.post(f"/api/batches/{sid}/scan/finish", headers=HEADERS).status_code == 409
    assert client.post(f"/api/batches/{sid}/scan/discard", headers=HEADERS, json={"what": "bundle"}).status_code == 409

    assert client.post(f"/api/batches/{sid}/scan/cancel", headers=HEADERS).status_code == 202
    assert store.load(sid).scan.run.cancel is True

    # A second batch does not get the scanner while the first one is scanning
    second_batch = create_scan(client)["id"]
    reply = client.post(f"/api/batches/{second_batch}/scan/start", headers=HEADERS, json={"side": "front"})
    assert reply.status_code == 409 and "anderen Stapel" in reply.json()["detail"]
    assert store.load(second_batch).scan.bundles == [] and not store.load(second_batch).scan.run.running


def test_scan_flow_up_to_preparation(environment) -> None:
    client, worker, store, settings = environment
    sid = create_scan(client)["id"]

    def scan_pass(side: str, *idents: int) -> None:
        worker.device.load_paper(*idents)
        assert client.post(f"/api/batches/{sid}/scan/start", headers=HEADERS, json={"side": side}).status_code == 202
        scanner = worker.device.client()
        jobs.scan_side(store, settings, scanner, sid)
        scanner.close()
        worker.scan_taken = None

    scan_pass("front", 1, 3)
    scan_pass("back", 4)
    data = client.get(f"/api/batches/{sid}").json()
    assert data["scan"]["bundles"] == [{"front": 2, "back": 1, "flatbed": False}]
    assert (data["metrics"]["pages_total"], data["metrics"]["bundles"]) == (3, 0)

    # Thumbnails of the scanned pages
    image = client.get(f"/api/batches/{sid}/scan/1/back/1")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert image.headers["cache-control"] == "no-store"
    for path in ("1/back/2", "2/front/1", "1/seitlich/1", "0/front/1", "1/back/2/full", "1/front/1/large"):
        assert client.get(f"/api/batches/{sid}/scan/{path}").status_code == 404
    # The large view gets the page as the scanner delivered it
    full = client.get(f"/api/batches/{sid}/scan/1/front/2/full")
    assert full.status_code == 200 and full.content == scan_jpeg(3)
    assert full.headers["cache-control"] == "no-store" and len(full.content) > len(image.content)

    reply = client.post(f"/api/batches/{sid}/scan/finish", headers=HEADERS)
    assert reply.status_code == 409 and "Bündel 1 ist unvollständig" in reply.json()["detail"]

    reply = client.post(f"/api/batches/{sid}/scan/discard", headers=HEADERS, json={"what": "back"})
    assert reply.status_code == 200 and reply.json()["scan"]["bundles"] == [{"front": 2, "back": 0, "flatbed": False}]
    scan_pass("back", 4, 2)
    assert client.get(f"/api/batches/{sid}").json()["metrics"]["bundles"] == 1

    reply = client.post(f"/api/batches/{sid}/scan/finish", headers=HEADERS)
    assert reply.status_code == 202 and reply.json()["status"] == "preparing"
    assert reply.json()["pages_total"] == 4
    assert worker.scan_jobs[-1] == ("preparation", sid)
    assert client.post(f"/api/batches/{sid}/scan/start", headers=HEADERS, json={"side": "front"}).status_code == 409

    jobs.prepare(store, settings, sid)
    data = client.get(f"/api/batches/{sid}").json()
    assert data["status"] == "analyzing" and len(data["pages"]) == 4
    assert client.get(f"/api/batches/{sid}/pages/4/thumb").status_code == 200


def test_scan_finish_without_pages_and_page_limit(environment) -> None:
    client, _, store, settings = environment
    sid = create_scan(client)["id"]
    reply = client.post(f"/api/batches/{sid}/scan/finish", headers=HEADERS)
    assert reply.status_code == 409 and "keine Seite" in reply.json()["detail"]

    with store.edit(sid) as batch:
        batch.scan.bundles = [Bundle(front=settings.max_pages // 2, back=settings.max_pages // 2)]
    reply = client.post(f"/api/batches/{sid}/scan/start", headers=HEADERS, json={"side": "front"})
    assert reply.status_code == 409 and "Grenze" in reply.json()["detail"]


def test_scan_calls_only_for_scan_batches(environment, tmp_path: Path) -> None:
    client = environment[0]
    sid = upload_pdf(client, tmp_path, [1], [2]).json()["id"]
    assert client.post(f"/api/batches/{sid}/scan/start", headers=HEADERS, json={"side": "front"}).status_code == 409
    assert client.post(f"/api/batches/{sid}/scan/finish", headers=HEADERS).status_code == 409
    assert client.post(f"/api/batches/{sid}/scan/discard", headers=HEADERS, json={"what": "bundle"}).status_code == 409
    assert client.get(f"/api/batches/{sid}/scan/1/front/1").status_code == 404


# --- Flatbed and crop ------------------------------------------------------


def test_flatbed_and_crop_in_the_scan_view(environment) -> None:
    client, worker, store, settings = environment
    assert client.get("/api/scanner").json()["flatbed"] is True
    sid = create_scan(client)["id"]
    worker.device.flatbed = weak_evidence()

    reply = client.post(f"/api/batches/{sid}/scan/start", headers=HEADERS, json={"side": "front", "source": "flatbed"})
    assert reply.status_code == 202
    assert reply.json()["scan"]["run"]["source"] == "flatbed"
    assert reply.json()["scan"]["bundles"] == [{"front": 0, "back": 0, "flatbed": True}]
    scanner = worker.device.client()
    jobs.scan_side(store, settings, scanner, sid)
    scanner.close()
    worker.scan_taken = None
    assert worker.device.sources == ["Platen"]
    reply = client.post(f"/api/batches/{sid}/scan/start", headers=HEADERS, json={"side": "back", "source": "flatbed"})
    assert reply.status_code == 409  # the flatbed has no back sides of its own

    # Detect content: frame around the small field
    crop = client.get(f"/api/batches/{sid}/scan/1/front/1/content").json()["crop"]
    assert crop[0] < 0.1 and crop[1] < 0.09 and 0.18 < crop[2] < 0.25 and 0.125 < crop[3] < 0.19
    assert client.get(f"/api/batches/{sid}/scan/1/front/2/content").status_code == 404

    path = f"/api/batches/{sid}/scan/1/front/1/crop"
    reply = client.put(path, headers=HEADERS, json={"crop": crop})
    assert reply.status_code == 200 and reply.json()["scan"]["crops"] == {"1/front/1": crop}
    for wrong in ([0.5, 0.1, 0.4, 0.9], [0, 0, 1.2, 1], [0.1, 0.1, 0.12, 0.9], [0.1, 0.2, 0.3]):
        assert client.put(path, headers=HEADERS, json={"crop": wrong}).status_code == 422
    for missing in ("1/front/2", "2/front/1", "1/back/1", "1/quer/1"):
        reply = client.put(f"/api/batches/{sid}/scan/{missing}/crop", headers=HEADERS, json={"crop": crop})
        assert reply.status_code == 404
    # The whole page or null removes the crop
    assert client.put(path, headers=HEADERS, json={"crop": [0, 0, 1, 1]}).json()["scan"]["crops"] == {}
    client.put(path, headers=HEADERS, json={"crop": crop})
    assert client.put(path, headers=HEADERS, json={"crop": None}).json()["scan"]["crops"] == {}

    # Discard the last page of a flatbed bundle: the empty bundle is dropped
    client.put(path, headers=HEADERS, json={"crop": crop})
    reply = client.post(f"/api/batches/{sid}/scan/discard", headers=HEADERS, json={"what": "page"})
    assert reply.status_code == 200
    assert reply.json()["scan"]["bundles"] == [] and reply.json()["scan"]["crops"] == {}
    assert client.post(f"/api/batches/{sid}/scan/discard", headers=HEADERS, json={"what": "page"}).status_code == 409


def test_crop_in_the_review(environment, tmp_path: Path) -> None:
    client, _, store, _ = environment
    sid = in_review(environment, tmp_path)
    pages = client.get(f"/api/batches/{sid}").json()["pages"]
    assert all(s["crop"] is None for s in pages)

    payload = [{"id": s["id"], "doc_start": s["doc_start"]} for s in pages]
    payload[1]["crop"] = [0.1, 0.2, 0.61234567, 0.8]
    assert client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": payload}).status_code == 200
    assert store.load(sid).pages[1].crop == [0.1, 0.2, 0.6123, 0.8]

    payload[1]["crop"] = [0.6, 0.2, 0.5, 0.8]
    assert client.put(f"/api/batches/{sid}/review", headers=HEADERS, json={"pages": payload}).status_code == 422
    assert store.load(sid).pages[1].crop == [0.1, 0.2, 0.6123, 0.8]  # unchanged

    # The import gets the crop per page
    assert client.post(f"/api/batches/{sid}/import", headers=HEADERS, json={"tag_mode": "none"}).status_code == 202
    document = store.load(sid).documents[0]
    assert document.crops[document.pages.index(2)] == [0.1, 0.2, 0.6123, 0.8]
    assert document.crops.count(None) == len(document.pages) - 1

    # Detect content for a page of the batch: the test pages are printed right up to the edge
    reply = client.get(f"/api/batches/{sid}/pages/1/content")
    assert reply.status_code == 200 and "crop" in reply.json()
    assert client.get(f"/api/batches/{sid}/pages/99/content").status_code == 404


# --- Renaming and inbox folder ---------------------------------------------


def test_rename_batch(environment, tmp_path: Path) -> None:
    client, _, store, _ = environment
    sid = upload_pdf(client, tmp_path, [1, 3], [4, 2]).json()["id"]
    path = f"/api/batches/{sid}/name"

    reply = client.put(path, headers=HEADERS, json={"name": "  Ordner   Rente 2015 "})
    assert reply.status_code == 200 and reply.json()["name"] == "Ordner Rente 2015"
    assert store.load(sid).name == "Ordner Rente 2015"
    assert client.get(f"/api/batches/{sid}").json()["name"] == "Ordner Rente 2015"

    assert client.put(path, headers=HEADERS, json={"name": "   "}).status_code == 422
    assert client.put(path, headers=HEADERS, json={"name": "x" * 121}).status_code == 422
    assert client.put(path, json={"name": "ohne Schutzkopf"}).status_code == 403
    assert client.put("/api/batches/0123456789ab/name", headers=HEADERS, json={"name": "x"}).status_code == 404
    assert store.load(sid).name == "Ordner Rente 2015"


@pytest.mark.parametrize("status", [BatchStatus.IMPORTING, BatchStatus.IMPORTED])
def test_renaming_ends_with_the_import(environment, tmp_path: Path, status: BatchStatus) -> None:
    client, _, store, _ = environment
    sid = in_review(environment, tmp_path)
    assert client.put(f"/api/batches/{sid}/name", headers=HEADERS, json={"name": "In der Prüfung"}).status_code == 200
    with store.edit(sid) as batch:
        batch.status = status
    reply = client.put(f"/api/batches/{sid}/name", headers=HEADERS, json={"name": "Zu spät"})
    assert reply.status_code == 409 and "Übernahme" in reply.json()["detail"]
    assert store.load(sid).name == "In der Prüfung"


def test_without_inbox_folder(environment) -> None:
    client = environment[0]
    assert client.get("/api/config").json()["inbox"] is False
    state = client.get("/api/inbox").json()
    assert (state["active"], state["waiting"], state["rejected"]) == (False, 0, [])
    assert client.get("/api/status").json()["inbox"] == state
    assert client.post("/api/inbox/cleanup", headers=HEADERS).status_code == 409


def test_inbox_folder_in_the_api(settings: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "inbox_dir"
    settings = replace(
        settings,
        paperless_api_token="",
        anthropic_api_key="",
        inbox_dir=folder,
        inbox_share="//server/paperless_split",
    )
    with TestClient(create_app(settings, FakeWorker())) as client:
        assert client.get("/api/config").json()["inbox"] is True
        make_pdf(folder / "p_split_1.pdf", [1, 2])
        (folder / "rejected" / "alt.pdf").write_bytes(b"%PDF-1.4 kaputt")

        state = client.get("/api/inbox").json()
        assert (state["active"], state["waiting"]) == (True, 1)
        assert (state["folder"], state["share"]) == (str(folder), "//server/paperless_split")
        assert client.get("/api/status").json()["inbox"]["waiting"] == 1

        assert client.post("/api/inbox/cleanup").status_code == 403
        assert client.post("/api/inbox/cleanup", headers=HEADERS).json() == {"deleted": 1}
        assert not (folder / "rejected" / "alt.pdf").exists() and (folder / "p_split_1.pdf").exists()


def test_source_and_file_are_in_the_summary(environment, tmp_path: Path) -> None:
    client, _, store, _ = environment
    staging = store.tmp_dir / "staging"
    staging.mkdir()
    make_pdf(staging / "000.pdf", [1, 2])
    batch = store.create_from_files("Scan 27.11.2026 14:32", "single", True, staging, [2], "inbox", "p_split_1.pdf")
    data = client.get(f"/api/batches/{batch.id}").json()
    assert (data["source"], data["source_file"]) == ("inbox", "p_split_1.pdf")
    metrics = data["metrics"]
    assert (metrics["source"], metrics["source_file"]) == ("inbox", "p_split_1.pdf")
    assert metrics["pages_total"] == 2
    uploaded = upload_pdf(client, tmp_path, [1], [2]).json()
    assert (uploaded["source"], uploaded["source_file"]) == ("upload", "")


def test_size_limit_without_content_length(settings: Settings) -> None:
    settings = replace(settings, paperless_api_token="", anthropic_api_key="", max_upload_mb=1)
    with TestClient(create_app(settings, FakeWorker())) as client:

        def chunks():
            yield b'--x\r\nContent-Disposition: form-data; name="front"; filename="a.pdf"\r\n\r\n'
            for _ in range(3):
                yield b"%" * (512 * 1024)

        reply = client.post(
            "/api/batches",
            headers={**HEADERS, "Content-Type": "multipart/form-data; boundary=x"},
            content=chunks(),
        )
        assert reply.status_code == 413 and "1 MB" in reply.json()["detail"]
        assert list(Store(settings.data_dir).batches_dir.iterdir()) == []

        # With the header the request is rejected before reading
        large = client.post("/api/batches", headers={**HEADERS, "Content-Length": str(2 * 1024 * 1024)}, content=b"x")
        assert large.status_code == 413


def test_without_allowed_origins_only_the_own_origin_may_write(settings: Settings, tmp_path: Path) -> None:
    app = create_app(replace(settings, allowed_origins=()), FakeWorker())
    with TestClient(app, base_url="https://split.example.org") as client:
        guard = {"X-Requested-With": "paperless-split"}
        own = client.post("/api/cleanup", headers={**guard, "Origin": "https://split.example.org"})
        foreign = client.post("/api/cleanup", headers={**guard, "Origin": "https://evil.example.com"})
        proxied = client.post(
            "/api/cleanup",
            headers={**guard, "Origin": "https://public.example.org", "X-Forwarded-Host": "public.example.org"},
        )
    assert (own.status_code, foreign.status_code, proxied.status_code) == (200, 403, 200)
