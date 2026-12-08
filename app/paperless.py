"""Paperless-ngx API: resolve tags, upload a document, follow its processing, attach a note."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from .messages import M, Text


class PaperlessError(Exception):
    """Paperless did not answer as expected. The message is meant for the user."""


@dataclass(frozen=True)
class TaskState:
    """State of the processing task Paperless started for an uploaded document."""

    complete: bool
    success: bool = False
    document_id: int | None = None
    message: Text = ""

    @property
    def duplicate(self) -> bool:
        """Paperless rejected the document because it already has the same file."""
        return not self.success and isinstance(self.message, str) and "duplicate" in self.message.lower()

    @property
    def duplicate_of(self) -> int | None:
        """ID of the existing document for a duplicate, if Paperless names it."""
        hit = re.search(r"#(\d+)", self.message)
        return int(hit.group(1)) if self.duplicate and hit else None


class PaperlessClient:
    """Client for the REST API of Paperless-ngx, authenticated with an API token."""

    def __init__(self, base_url: str, token: str, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Token {token}", "Accept": "application/json; version=9"},
            timeout=httpx.Timeout(30.0, read=120.0, write=300.0),
            transport=transport,
        )

    def close(self) -> None:
        """Closes the HTTP connections."""
        self._http.close()

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            reply = self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as error:
            raise PaperlessError(M("paperless.timeout")) from error
        except httpx.HTTPError as error:
            raise PaperlessError(M("paperless.unreachable")) from error
        if reply.status_code == 401:
            raise PaperlessError(M("paperless.token"))
        if reply.status_code == 403:
            raise PaperlessError(M("paperless.permission", method=method, path=path))
        if reply.status_code >= 400:
            raise PaperlessError(
                M("paperless.http", status=reply.status_code, method=method, path=path, text=reply.text[:200])
            )
        return reply

    @staticmethod
    def _json(reply: httpx.Response):
        """Content of a response as JSON.

        If, say, a proxy delivers an HTML page instead of Paperless, that is a PaperlessError and not an
        unexpected crash of the import.
        """
        try:
            return reply.json()
        except ValueError as error:
            path = reply.request.url.path
            raise PaperlessError(M("paperless.no_json", path=path)) from error

    def connection(self) -> dict[str, str]:
        """Checks reachability and token. Returns the Paperless version (the profile does not name a user)."""
        reply = self._request("GET", "/api/profile/")
        return {"version": reply.headers.get("x-version", "")}

    def tag_ids(self, names: list[str]) -> list[int]:
        """IDs for tag names. A tag that is missing or invisible to the user is an error."""
        ids: list[int] = []
        for name in names:
            data = self._json(self._request("GET", "/api/tags/", params={"name__iexact": name, "page_size": 5}))
            hit = [t for t in data.get("results", []) if str(t.get("name", "")).lower() == name.lower()]
            if not hit:
                raise PaperlessError(M("paperless.tag_missing", name=name))
            ids.append(int(hit[0]["id"]))
        return ids

    def upload_pdf(self, file: Path, title: str, tag_ids: list[int], filename: str) -> str:
        """Hands a PDF to Paperless. Returns the task ID of the processing."""
        fields: dict[str, str | list[str]] = {"tags": [str(t) for t in tag_ids]}
        if title:
            fields["title"] = title
        with open(file, "rb") as f:
            reply = self._request(
                "POST",
                "/api/documents/post_document/",
                data=fields,
                files={"document": (filename, f, "application/pdf")},
            )
        task_id = self._json(reply)
        if not isinstance(task_id, str) or not task_id:
            raise PaperlessError(M("paperless.no_task"))
        return task_id

    def task(self, task_id: str) -> TaskState:
        """State of the processing of an uploaded document."""
        data = self._json(self._request("GET", "/api/tasks/", params={"task_id": task_id}))
        entries = data.get("results", []) if isinstance(data, dict) else data
        if not entries:
            return TaskState(complete=False)  # not in the task list yet
        entry = entries[0]
        status = str(entry.get("status", "")).upper()
        message = str(entry.get("result") or "")
        if status == "SUCCESS":
            document = entry.get("related_document")
            return TaskState(
                complete=True, success=True, document_id=int(document) if document else None, message=message
            )
        if status in ("FAILURE", "REVOKED"):
            return TaskState(
                complete=True,
                success=False,
                message=message or M("paperless.processing_failed"),
            )
        return TaskState(complete=False)

    def note(self, document_id: int, text: str) -> None:
        """Attaches a note to a document (used for the source of a document)."""
        self._request("POST", f"/api/documents/{document_id}/notes/", json={"note": text})
