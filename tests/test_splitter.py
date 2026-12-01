from __future__ import annotations

from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import ValidationError

from app.splitter import (
    AiError,
    AnthropicAsker,
    PageVerdict,
    Usage,
    WindowResult,
    analyze,
    window,
)


def verdict(
    page: int, doc_start: bool = False, confidence: str = "high", reason: str = "", separator: bool = False
) -> PageVerdict:
    return PageVerdict(
        page=page,
        starts_new_document=doc_start,
        confidence=confidence,
        reason=reason,
        blank_or_separator=separator,
        title=f"Dok {page}" if doc_start else "",
    )


def test_windows_without_and_with_overlap() -> None:
    assert window(0, 20, 2) == []
    assert window(5, 20, 2) == [[0, 1, 2, 3, 4]]
    assert window(20, 20, 2) == [list(range(20))]
    parts = window(50, 20, 2)
    assert [(t[0], t[-1]) for t in parts] == [(0, 19), (18, 37), (36, 49)]
    assert sorted({p for t in parts for p in t}) == list(range(50))


def test_windows_last_window_is_never_only_overlap() -> None:
    assert [(t[0], t[-1]) for t in window(21, 20, 2)] == [(0, 19), (18, 20)]


def test_analysis_merges_overlap() -> None:
    asked: list[list[int]] = []

    def question(positions: list[int]) -> tuple[WindowResult, Usage]:
        asked.append(positions)
        first_item = positions[0] == 0
        # Every window takes its first page for the start of a document (it lacks the page before it).
        # The second window additionally sees a start at position 3.
        pages = [
            verdict(
                p + 1,
                doc_start=(p == positions[0]) or (not first_item and p == 3),
                reason="first_item" if first_item else "second_item",
            )
            for p in positions
        ]
        return WindowResult(pages=pages), Usage(100, 10)

    verdicts, usage = analyze(6, question, size=4, overlap=2)
    assert asked == [[0, 1, 2, 3], [2, 3, 4, 5]]
    assert (usage.input, usage.output) == (200, 20)
    assert [verdicts[p].starts_new_document for p in range(6)] == [True, False, False, True, False, False]
    # Position 2 is the first page of the second window: the verdict of the first window applies
    assert verdicts[2].reason == "first_item"
    # Position 3 is in the overlap and has a predecessor in the second window: the later verdict applies
    assert verdicts[3].reason == "second_item"


def test_analysis_first_page_always_starts() -> None:
    def question(positions: list[int]) -> tuple[WindowResult, Usage]:
        return WindowResult(pages=[verdict(p + 1) for p in positions]), Usage()

    verdicts, _ = analyze(3, question, 20, 2)
    assert verdicts[0].starts_new_document


@pytest.mark.parametrize("delivers", [[1, 2], [1, 2, 3, 4], [1, 2, 2]])
def test_analysis_requires_exactly_one_verdict_per_page(delivers: list[int]) -> None:
    def question(positions: list[int]) -> tuple[WindowResult, Usage]:
        return WindowResult(pages=[verdict(s) for s in delivers]), Usage()

    with pytest.raises(AiError, match="genau ein Urteil"):
        analyze(3, question, 20, 2)


def test_analysis_aborts_at_the_cost_limit() -> None:
    calls: list[int] = []

    def question(positions: list[int]) -> tuple[WindowResult, Usage]:
        calls.append(positions[0])
        return WindowResult(pages=[verdict(p + 1) for p in positions]), Usage(1000, 100)

    with pytest.raises(AiError, match="Kostengrenze"):
        analyze(10, question, 4, 2, after_window=lambda done, v: v.input < 2000)
    assert calls == [0, 2]


def test_analysis_limit_in_the_last_window_is_no_abort() -> None:
    def question(positions: list[int]) -> tuple[WindowResult, Usage]:
        return WindowResult(pages=[verdict(p + 1) for p in positions]), Usage(1000, 100)

    verdicts, _ = analyze(3, question, 20, 2, after_window=lambda done, v: False)
    assert len(verdicts) == 3


# --- Anthropic integration with a fake ---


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


def _asker(client: FakeClient, model: str = "claude-sonnet-5-5") -> AnthropicAsker:
    return AnthropicAsker(client, model, "medium", "PROMPT", lambda position: b"jpeg")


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
