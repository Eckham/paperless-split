"""The Anthropic provider against a fake of the SDK client: what goes to the API and how answers are read."""

from __future__ import annotations

from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import ValidationError

from app.ai.splitter import Asker, WindowResult
from app.llm.anthropic_api import AnthropicProvider
from app.llm.base import AiError, ResponseTruncated, TextPart
from tests.test_splitter import verdict


class FakeClient:
    def __init__(self, reply=None, error: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self._reply = reply
        self._error = error
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))
        self.options: list[dict] = []

    def with_options(self, **options):
        self.options.append(options)
        return self

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return self._reply


def _reply(stop_reason: str = "end_turn", parsed=None) -> SimpleNamespace:
    return SimpleNamespace(
        stop_reason=stop_reason,
        parsed_output=parsed,
        usage=SimpleNamespace(input_tokens=1234, output_tokens=56),
        _request_id="req_test",
    )


def provider(client: FakeClient, model: str = "claude-sonnet-5-5") -> AnthropicProvider:
    return AnthropicProvider("", model, client=client)


def _asker(client: FakeClient, model: str = "claude-sonnet-5-5") -> Asker:
    return Asker(provider(client, model), "medium", "PROMPT", lambda position: b"jpeg")


def test_asker_builds_request_and_reads_answer() -> None:
    result = WindowResult(pages=[verdict(3), verdict(4, doc_start=True)])
    client = FakeClient(_reply(parsed=result))
    received, usage = _asker(client)([2, 3])
    assert received is result
    assert (usage.input, usage.output) == (1234, 56)

    request = client.calls[0]
    assert request["model"] == "claude-sonnet-5-5"
    assert request["system"] == "PROMPT"
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"] == {"effort": "medium"}
    assert request["output_format"] is WindowResult
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    content = request["messages"][0]["content"]
    assert [b["type"] for b in content] == ["text", "image", "text", "image", "text"]
    assert content[0]["text"] == "Seite 3"
    assert content[1]["source"]["media_type"] == "image/jpeg"
    assert "Seiten 3 bis 4" in content[-1]["text"]
    assert "nicht die erste Seite" in content[-1]["text"]


def test_asker_haiku_without_server_side_fallback() -> None:
    client = FakeClient(_reply(parsed=WindowResult(pages=[verdict(1)])))
    _asker(client, "claude-haiku-5-5")([0])
    request = client.calls[0]
    assert request["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in request
    assert "betas" not in request


def test_asker_first_window_mentions_batch_start() -> None:
    client = FakeClient(_reply(parsed=WindowResult(pages=[verdict(1)])))
    _asker(client)([0])
    assert "erste Seite des Stapels" in client.calls[0]["messages"][0]["content"][-1]["text"]


@pytest.mark.parametrize(
    ("stop_reason", "pattern"),
    [("refusal", "abgelehnt"), ("max_tokens", "abgeschnitten"), ("end_turn", "keine auswertbare")],
)
def test_asker_reports_unusable_answers(stop_reason: str, pattern: str) -> None:
    client = FakeClient(_reply(stop_reason=stop_reason, parsed=None))
    with pytest.raises(AiError, match=pattern):
        _asker(client)([0])


def test_asker_reports_a_truncated_answer() -> None:
    # At the output limit the JSON ends in the middle of the text: the SDK then fails while parsing the answer
    try:
        WindowResult.model_validate_json('{"seiten":[{"seite":1,"grund":"abgeschn')
    except ValidationError as truncated:
        error = truncated
    with pytest.raises(AiError, match=r"abgeschnitten.*SPLIT_WINDOW"):
        _asker(FakeClient(error=error))([0])


def test_asker_translates_connection_errors() -> None:
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    with pytest.raises(AiError, match="nicht erreichbar"):
        _asker(FakeClient(error=error))([0])


def test_asker_translates_timeout() -> None:
    error = anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    with pytest.raises(AiError, match="Zeitüberschreitung"):
        _asker(FakeClient(error=error))([0])


def test_translates_status_errors_and_names_the_provider() -> None:
    def status_error(kind: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
        request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        return kind("nein", response=httpx2.Response(status, request=request), body=None)

    cases = [
        (anthropic.AuthenticationError, 401, "Schlüssel für die Anthropic-API ist ungültig"),
        (anthropic.PermissionDeniedError, 403, "darf dieses Modell nicht nutzen"),
        (anthropic.NotFoundError, 404, "Modell „claude-sonnet-5-5“ gibt es nicht"),
        (anthropic.RateLimitError, 429, "Anthropic-API meldet zu viele Anfragen"),
        (anthropic.BadRequestError, 400, "Anthropic-API hat die Anfrage abgelehnt: nein"),
        (anthropic.InternalServerError, 500, r"Anthropic-API meldet einen Fehler \(HTTP 500\)"),
    ]
    for kind, status, pattern in cases:
        with pytest.raises(AiError, match=pattern):
            _asker(FakeClient(error=status_error(kind, status)))([0])


def test_effort_and_output_limit_are_per_request() -> None:
    client = FakeClient(_reply(parsed=WindowResult(pages=[verdict(1)])))
    provider(client).ask("S", [TextPart("x")], WindowResult, "test", effort="low", max_tokens=32000, timeout=600.0)
    request = client.calls[0]
    assert request["output_config"] == {"effort": "low"} and request["max_tokens"] == 32000
    assert client.options == [{"timeout": 600.0}]
    assert request["messages"][0]["content"] == [{"type": "text", "text": "x"}]


def test_truncated_answer_is_its_own_error() -> None:
    client = FakeClient(_reply(stop_reason="max_tokens"))
    with pytest.raises(ResponseTruncated):
        provider(client).ask("S", [TextPart("x")], WindowResult, "test")


def test_check_asks_for_the_model() -> None:
    asked: list[str] = []
    client = FakeClient()
    client.models = SimpleNamespace(retrieve=asked.append)
    provider(client, "claude-haiku-5-5").check()
    assert asked == ["claude-haiku-5-5"] and client.options == [{"timeout": 15.0, "max_retries": 0}]

    def missing(model: str) -> None:
        request = httpx2.Request("GET", "https://api.anthropic.com/v1/models/x")
        raise anthropic.NotFoundError("nein", response=httpx2.Response(404, request=request), body=None)

    client.models = SimpleNamespace(retrieve=missing)
    with pytest.raises(AiError, match="gibt es nicht"):
        provider(client).check()
