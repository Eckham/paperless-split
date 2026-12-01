from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.paperless import PaperlessClient, PaperlessError


def client(handler) -> PaperlessClient:
    return PaperlessClient("http://paperless:8000", "geheim", transport=httpx.MockTransport(handler))


def test_connection_reads_version() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Token geheim"
        assert request.url.path == "/api/profile/"
        return httpx.Response(200, json={"email": ""}, headers={"X-Version": "3.4.2"})

    assert client(handler).connection() == {"version": "3.4.2"}


def test_tag_ids() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.params["name__iexact"]
        hit = {"paperless-gpt": [{"id": 7, "name": "paperless-gpt"}]}.get(name, [])
        return httpx.Response(200, json={"count": len(hit), "results": hit})

    assert client(handler).tag_ids(["paperless-gpt"]) == [7]
    with pytest.raises(PaperlessError, match="nicht sichtbar"):
        client(handler).tag_ids(["gibt-es-nicht"])


def test_upload_sends_title_and_tags(tmp_path: Path) -> None:
    file = tmp_path / "001.pdf"
    file.write_bytes(b"%PDF-1.7 inhalt")
    seen: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/documents/post_document/"
        seen["body"] = request.read()
        return httpx.Response(200, json="4f3c2f5e-task")

    assert client(handler).upload_pdf(file, "Rechnung 03/2019", [7, 9], "Ordner - 001.pdf") == "4f3c2f5e-task"
    body = seen["body"]
    assert b'name="title"\r\n\r\nRechnung 03/2019' in body
    assert body.count(b'name="tags"') == 2
    assert b'filename="Ordner - 001.pdf"' in body
    assert b"%PDF-1.7 inhalt" in body


def test_upload_without_task_id_is_an_error(tmp_path: Path) -> None:
    file = tmp_path / "001.pdf"
    file.write_bytes(b"%PDF-1.7")
    with pytest.raises(PaperlessError, match="keine Task-ID"):
        client(lambda request: httpx.Response(200, json={"detail": "ok"})).upload_pdf(file, "", [], "x.pdf")


@pytest.mark.parametrize(
    ("entries", "complete", "success", "document"),
    [
        ([], False, False, None),
        ([{"status": "PENDING"}], False, False, None),
        ([{"status": "STARTED"}], False, False, None),
        (
            [
                {
                    "status": "SUCCESS",
                    "related_document": "1201",
                    "result": "Success. New document id 1201 created",
                }
            ],
            True,
            True,
            1201,
        ),
        ([{"status": "FAILURE", "result": "broken"}], True, False, None),
    ],
)
def test_task_state(entries: list[dict], complete: bool, success: bool, document: int | None) -> None:
    state = client(lambda request: httpx.Response(200, json=entries)).task("abc")
    assert (state.complete, state.success, state.document_id) == (complete, success, document)


def test_task_state_with_paginated_response() -> None:
    reply = {"count": 1, "results": [{"status": "SUCCESS", "related_document": 5}]}
    assert client(lambda request: httpx.Response(200, json=reply)).task("abc").document_id == 5


def test_duplicate_is_detected() -> None:
    message = "Ordner - 001.pdf: Not consuming Ordner - 001.pdf: It is a duplicate of Rechnung (#1042)."
    state = client(lambda request: httpx.Response(200, json=[{"status": "FAILURE", "result": message}])).task("abc")
    assert state.duplicate
    assert state.duplicate_of == 1042


def test_note() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["json"] = json.loads(request.read())
        return httpx.Response(200, json=[])

    client(handler).note(1201, "Herkunft: Ordner Versicherungen 2019")
    assert seen == {
        "path": "/api/documents/1201/notes/",
        "json": {"note": "Herkunft: Ordner Versicherungen 2019"},
    }


@pytest.mark.parametrize(("status", "pattern"), [(401, "Token"), (403, "Recht"), (500, "HTTP 500")])
def test_error_responses(status: int, pattern: str) -> None:
    with pytest.raises(PaperlessError, match=pattern):
        client(lambda request: httpx.Response(status, text="nein")).connection()


def test_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("keine Verbindung")

    with pytest.raises(PaperlessError, match="nicht erreichbar"):
        client(handler).connection()


def test_response_without_json_is_a_paperless_error(tmp_path: Path) -> None:
    # For example an error page of the proxy with status 200: not a crash of the import but a message
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>Wartung</html>")

    file = tmp_path / "001.pdf"
    file.write_bytes(b"%PDF-1.7")
    with pytest.raises(PaperlessError, match="kein JSON"):
        client(handler).upload_pdf(file, "", [], "x.pdf")
    with pytest.raises(PaperlessError, match="kein JSON"):
        client(handler).task("abc")
    with pytest.raises(PaperlessError, match="kein JSON"):
        client(handler).tag_ids(["paperless-gpt"])
