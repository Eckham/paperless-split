from __future__ import annotations

import pytest

from app.llm.base import ImagePart, TextPart
from app.splitter import (
    AiError,
    Asker,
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


# --- Asker against a provider -------------------------------------------------


class FakeProvider:
    """Provider that records what it is asked and answers with what it was given."""

    name = "fake"
    model = "fake-1"
    effort_levels = ("low", "medium", "high")
    timeout = 180.0
    host = ""

    def __init__(self, reply=None, error: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self._reply = reply
        self._error = error

    def ask(self, system, parts, response_model, purpose, **options):
        self.calls.append({"system": system, "parts": parts, "response_model": response_model, **options})
        if self._error:
            raise self._error
        return self._reply, Usage(1234, 56)


def test_asker_hands_the_pages_to_the_provider() -> None:
    result = WindowResult(pages=[verdict(3), verdict(4, doc_start=True)])
    provider = FakeProvider(result)
    asker = Asker(provider, "medium", "PROMPT", lambda position: f"jpeg{position}".encode())
    received, usage = asker([2, 3])
    assert received is result and (usage.input, usage.output) == (1234, 56)

    request = provider.calls[0]
    assert (request["system"], request["response_model"], request["effort"]) == ("PROMPT", WindowResult, "medium")
    parts = request["parts"]
    assert [type(part) for part in parts] == [TextPart, ImagePart, TextPart, ImagePart, TextPart]
    assert (parts[0].text, parts[1].jpeg, parts[3].jpeg) == ("Seite 3", b"jpeg2", b"jpeg3")
    assert "Seiten 3 bis 4" in parts[-1].text


def test_asker_passes_errors_of_the_provider_on() -> None:
    asker = Asker(FakeProvider(error=AiError("kaputt")), "", "PROMPT", lambda position: b"jpeg")
    with pytest.raises(AiError, match="kaputt"):
        asker([0])
