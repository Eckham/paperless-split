"""The OpenAI-compatible provider against a fake of the SDK client."""

from __future__ import annotations

from types import SimpleNamespace

import httpx2
import openai
import pytest
from openai.types.chat import ChatCompletion
from pydantic import ValidationError

from app.ai.splitter import WindowResult
from app.llm.base import AiError, ImagePart, ResponseTruncated, TextPart
from app.llm.openai_api import OpenAIProvider
from tests.test_splitter import verdict

URL = "https://api.openai.com/v1/chat/completions"


class FakeClient:
    def __init__(self, reply=None, error: Exception | None = None, models: list[str] | None = None) -> None:
        self.calls: list[dict] = []
        self.options: list[dict] = []
        self._reply = reply
        self._error = error
        self._models = models
        self.chat = SimpleNamespace(completions=SimpleNamespace(parse=self._parse))
        self.models = SimpleNamespace(retrieve=self._retrieve, list=self._list)

    def with_options(self, **options):
        self.options.append(options)
        return self

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return self._reply

    def _retrieve(self, model: str):
        if self._error:
            raise self._error
        return SimpleNamespace(id=model)

    def _list(self):
        if self._models is None:
            raise status_error(openai.NotFoundError, 404)
        return [SimpleNamespace(id=name) for name in self._models]


def _reply(parsed=None, finish_reason: str = "stop", refusal: str | None = None, usage=(1234, 56)) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish_reason, message=SimpleNamespace(parsed=parsed, refusal=refusal))],
        usage=SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]) if usage else None,
        _request_id="req_test",
    )


def status_error(kind: type[openai.APIStatusError], status: int) -> openai.APIStatusError:
    return kind("nein", response=httpx2.Response(status, request=httpx2.Request("POST", URL)), body=None)


def provider(client: FakeClient, base_url: str = "") -> OpenAIProvider:
    return OpenAIProvider("sk-test", "gpt-test", base_url, client=client)


def ask(client: FakeClient, **options):
    parts = [TextPart("Seite 1"), ImagePart(b"jpeg"), TextPart("Beurteile Seite 1.")]
    return provider(client).ask("PROMPT", parts, WindowResult, "test", **options)


def test_builds_the_request_and_reads_the_answer() -> None:
    result = WindowResult(pages=[verdict(1, doc_start=True)])
    client = FakeClient(_reply(parsed=result))
    received, usage = ask(client)
    assert received is result and (usage.input, usage.output) == (1234, 56)

    request = client.calls[0]
    assert request["model"] == "gpt-test" and request["response_format"] is WindowResult
    system, user = request["messages"]
    assert system == {"role": "system", "content": "PROMPT"} and user["role"] == "user"
    assert [part["type"] for part in user["content"]] == ["text", "image_url", "text"]
    assert user["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,anBlZw=="
    # Neither an effort nor an output limit unless asked for: models without reasoning and compatible servers
    # reject parameters they do not know
    assert set(request) == {"model", "messages", "response_format"}
    assert client.options == []


def test_effort_and_timeout_only_when_given() -> None:
    client = FakeClient(_reply(parsed=WindowResult(pages=[verdict(1)])))
    ask(client, effort="low", max_tokens=32000, timeout=600.0)
    assert client.calls[0]["reasoning_effort"] == "low"
    assert "max_tokens" not in client.calls[0] and "max_completion_tokens" not in client.calls[0]
    assert client.options == [{"timeout": 600.0}]


def test_answer_without_usage_counts_nothing() -> None:
    client = FakeClient(_reply(parsed=WindowResult(pages=[verdict(1)]), usage=None))
    assert ask(client)[1].input == 0


@pytest.mark.parametrize(
    ("reply", "kind", "pattern"),
    [
        (_reply(finish_reason="length"), ResponseTruncated, "abgeschnitten.*SPLIT_WINDOW"),
        (_reply(refusal="No."), AiError, "abgelehnt"),
        (_reply(finish_reason="content_filter"), AiError, "abgelehnt"),
        (_reply(), AiError, "keine auswertbare"),
        (SimpleNamespace(choices=[], usage=None), AiError, "keine auswertbare"),
    ],
)
def test_reports_unusable_answers(reply, kind: type[Exception], pattern: str) -> None:
    with pytest.raises(kind, match=pattern):
        ask(FakeClient(reply))


def test_truncation_reported_by_the_sdk() -> None:
    error = openai.LengthFinishReasonError(completion=ChatCompletion.model_construct(usage=None))
    with pytest.raises(ResponseTruncated, match="abgeschnitten"):
        ask(FakeClient(error=error))


def test_answer_in_another_form_is_unreadable() -> None:
    # A server that does not enforce the schema: the SDK fails while validating the answer
    try:
        WindowResult.model_validate_json('{"seiten": []}')
    except ValidationError as wrong_form:
        error = wrong_form
    with pytest.raises(AiError, match="nicht die verlangte Form") as caught:
        ask(FakeClient(error=error))
    assert not isinstance(caught.value, ResponseTruncated)


def test_translates_errors_and_names_the_provider() -> None:
    cases = [
        (status_error(openai.AuthenticationError, 401), "Schlüssel für die OpenAI-API ist ungültig"),
        (status_error(openai.PermissionDeniedError, 403), "darf dieses Modell nicht nutzen"),
        (status_error(openai.NotFoundError, 404), "Modell „gpt-test“ gibt es nicht"),
        (status_error(openai.RateLimitError, 429), "OpenAI-API meldet zu viele Anfragen"),
        (status_error(openai.BadRequestError, 400), "OpenAI-API hat die Anfrage abgelehnt: nein"),
        (status_error(openai.InternalServerError, 500), r"OpenAI-API meldet einen Fehler \(HTTP 500\)"),
        (openai.APITimeoutError(request=httpx2.Request("POST", URL)), "OpenAI-API hat nicht rechtzeitig"),
        (openai.APIConnectionError(request=httpx2.Request("POST", URL)), "OpenAI-API ist nicht erreichbar"),
    ]
    for error, pattern in cases:
        with pytest.raises(AiError, match=pattern):
            ask(FakeClient(error=error))


def test_a_compatible_server_is_named_by_its_address() -> None:
    client = FakeClient(error=openai.APIConnectionError(request=httpx2.Request("POST", URL)))
    other = provider(client, "http://llm.example.org:1234/v1")
    assert other.host == "llm.example.org:1234" and provider(client).host == "api.openai.com"
    with pytest.raises(AiError, match=r"KI-API unter llm\.example\.org:1234 ist nicht erreichbar"):
        other.ask("S", [TextPart("x")], WindowResult, "test")


def test_client_without_a_key_for_a_local_server() -> None:
    local = OpenAIProvider("", "lokal", "http://llm.example.org:1234/v1")
    assert local._client.api_key == "none" and str(local._client.base_url) == "http://llm.example.org:1234/v1/"
    assert OpenAIProvider("sk-test", "gpt-test")._client.base_url.host == "api.openai.com"


def test_check_falls_back_to_the_list_of_models() -> None:
    client = FakeClient()
    provider(client).check()
    assert client.options == [{"timeout": 15.0, "max_retries": 0}]

    # The server knows no single model route but lists the model
    provider(FakeClient(error=status_error(openai.NotFoundError, 404), models=["andere", "gpt-test"])).check()
    with pytest.raises(AiError, match="gibt es nicht"):
        provider(FakeClient(error=status_error(openai.NotFoundError, 404), models=["andere"])).check()
    with pytest.raises(AiError, match="gibt es nicht"):
        provider(FakeClient(error=status_error(openai.NotFoundError, 404))).check()
    with pytest.raises(AiError, match="ungültig"):
        provider(FakeClient(error=status_error(openai.AuthenticationError, 401))).check()
