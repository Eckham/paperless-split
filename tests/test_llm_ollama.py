"""The Ollama provider against a fake server (httpx.MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.ai.splitter import WindowResult
from app.llm.base import AiError, ImagePart, ResponseTruncated, TextPart
from app.llm.ollama_api import OllamaProvider, messages
from tests.test_splitter import verdict

BASE = "http://ollama.example.org:11434"


class Server:
    """Records the requests and answers /api/chat and /api/show with what it was given."""

    def __init__(self, chat=None, show=None, status: int = 200, error: Exception | None = None) -> None:
        self.requests: list[tuple[str, dict]] = []
        self._chat = chat if chat is not None else {}
        self._show = show if show is not None else {"capabilities": ["completion", "vision"]}
        self._status = status
        self._error = error

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.url.path, json.loads(request.content)))
        if self._error:
            raise self._error
        body = self._chat if request.url.path == "/api/chat" else self._show
        if isinstance(body, str):
            return httpx.Response(self._status, text=body)
        return httpx.Response(self._status, json=body)


def chat_reply(result: WindowResult | str, done_reason: str = "stop", tokens=(1234, 56)) -> dict:
    content = result if isinstance(result, str) else result.model_dump_json()
    return {
        "model": "bild",
        "message": {"role": "assistant", "content": content},
        "done": True,
        "done_reason": done_reason,
        "prompt_eval_count": tokens[0],
        "eval_count": tokens[1],
    }


def provider(server: Server, num_ctx: int = 16384) -> OllamaProvider:
    return OllamaProvider(BASE + "/", "bild", num_ctx, transport=httpx.MockTransport(server))


def ask(server: Server, **options):
    parts = [TextPart("Seite 1"), ImagePart(b"jpeg"), TextPart("Seite 2"), ImagePart(b"jpeg2"), TextPart("Beurteile.")]
    return provider(server).ask("PROMPT", parts, WindowResult, "test", **options)


def test_builds_the_request_and_reads_the_answer() -> None:
    result = WindowResult(pages=[verdict(1, doc_start=True), verdict(2)])
    server = Server(chat_reply(result))
    received, usage = ask(server)
    assert received == result and (usage.input, usage.output) == (1234, 56)

    path, body = server.requests[0]
    assert path == "/api/chat" and body["model"] == "bild" and body["stream"] is False
    # The answer is bound to the schema of the answer model, the context is asked for explicitly
    assert body["format"] == WindowResult.model_json_schema()
    assert body["options"] == {"num_ctx": 16384, "temperature": 0}
    assert "think" not in body
    # One message per page, so that each image stays next to its page number
    assert body["messages"] == [
        {"role": "system", "content": "PROMPT"},
        {"role": "user", "content": "Seite 1", "images": ["anBlZw=="]},
        {"role": "user", "content": "Seite 2", "images": ["anBlZzI="]},
        {"role": "user", "content": "Beurteile."},
    ]


def test_an_image_without_a_text_before_it_gets_its_own_message() -> None:
    assert messages("S", [ImagePart(b"jpeg"), ImagePart(b"jpeg2")]) == [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "", "images": ["anBlZw==", "anBlZzI="]},
    ]


@pytest.mark.parametrize(("effort", "think"), [("low", "low"), ("HIGH", "HIGH"), ("off", False), ("true", True)])
def test_effort_becomes_think(effort: str, think) -> None:
    server = Server(chat_reply(WindowResult(pages=[verdict(1)])))
    ask(server, effort=effort)
    assert server.requests[0][1]["think"] == think


def test_reports_unusable_answers() -> None:
    result = WindowResult(pages=[verdict(1)])
    with pytest.raises(ResponseTruncated, match=r"abgeschnitten.*SPLIT_WINDOW"):
        ask(Server(chat_reply(result, done_reason="length")))
    with pytest.raises(AiError, match="nicht die verlangte Form") as caught:
        ask(Server(chat_reply('{"seiten": []}')))
    assert not isinstance(caught.value, ResponseTruncated)
    with pytest.raises(AiError, match="keine auswertbare"):
        ask(Server(chat_reply("  ")))
    with pytest.raises(AiError, match="keine auswertbare"):
        ask(Server("<html>proxy</html>"))


def test_warns_when_the_context_is_full(caplog: pytest.LogCaptureFixture) -> None:
    server = Server(chat_reply(WindowResult(pages=[verdict(1)]), tokens=(4000, 96)))
    provider(server, num_ctx=4096).ask("S", [TextPart("x")], WindowResult, "test")
    assert "OLLAMA_NUM_CTX" in caplog.text
    caplog.clear()
    provider(server, num_ctx=8192).ask("S", [TextPart("x")], WindowResult, "test")
    assert "OLLAMA_NUM_CTX" not in caplog.text


def test_translates_errors() -> None:
    with pytest.raises(AiError, match="Modell „bild“ gibt es nicht"):
        ask(Server({"error": "model 'bild' not found"}, status=404))
    with pytest.raises(AiError, match="Ollama-API hat die Anfrage abgelehnt: invalid format"):
        ask(Server({"error": "invalid format"}, status=400))
    with pytest.raises(AiError, match=r"Ollama-API meldet einen Fehler \(HTTP 500\)"):
        ask(Server({"error": "boom"}, status=500))
    with pytest.raises(AiError, match="Ollama-API ist nicht erreichbar"):
        ask(Server(error=httpx.ConnectError("nein")))
    with pytest.raises(AiError, match="Ollama-API hat nicht rechtzeitig"):
        ask(Server(error=httpx.ReadTimeout("zu spät")))


def test_check_wants_a_model_that_reads_images() -> None:
    server = Server()
    provider(server).check()
    assert server.requests == [("/api/show", {"model": "bild"})]
    # Older servers report no capabilities: nothing to object to
    provider(Server(show={"details": {}})).check()
    with pytest.raises(AiError, match="kann keine Bilder lesen"):
        provider(Server(show={"capabilities": ["completion"]})).check()
    with pytest.raises(AiError, match="gibt es nicht"):
        provider(Server(show={"error": "not found"}, status=404)).check()
    with pytest.raises(AiError, match="nicht erreichbar"):
        provider(Server(error=httpx.ConnectError("nein"))).check()


def test_host_for_the_privacy_note() -> None:
    assert provider(Server()).host == "ollama.example.org:11434"
