"""AI split: the model judges for every page whether a new document begins.

The batch is asked in overlapping windows so that every request stays small. The window logic is separate from
the API (AskFn), so it can be tested without a network. The request itself goes through a provider (app/llm).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from pydantic import BaseModel

from ..llm.base import HINT_SPLIT, AiError, ImagePart, Part, Provider, ResponseTruncated, TextPart, Usage
from ..messages import DEFAULT, M
from ..models import Confidence
from .ai_texts import ai_text

__all__ = [  # AiError, ResponseTruncated and Usage are part of this module's interface for its callers
    "HINT_SPLIT",
    "AiError",
    "AskFn",
    "Asker",
    "PageVerdict",
    "ResponseTruncated",
    "Usage",
    "WindowResult",
    "analyze",
    "page_images",
    "window",
]


class PageVerdict(BaseModel):
    """The AI's verdict on one page: does it start a new document, and why."""

    page: int
    starts_new_document: bool
    confidence: Confidence
    reason: str
    blank_or_separator: bool
    title: str


class WindowResult(BaseModel):
    """The AI's answer for one window: one verdict per page."""

    pages: list[PageVerdict]


# Answers one window: gets positions (0-based), returns verdicts with page = position + 1
AskFn = Callable[[list[int]], tuple[WindowResult, Usage]]


def window(count: int, size: int, overlap: int) -> list[list[int]]:
    """Splits 0..count-1 into windows of size `size` that overlap by `overlap` pages."""
    if count <= 0:
        return []
    step = size - overlap
    result: list[list[int]] = []
    start = 0
    while True:
        end = min(start + size, count)
        result.append(list(range(start, end)))
        if end == count:
            return result
        start += step


def _check(positions: Sequence[int], result: WindowResult) -> dict[int, PageVerdict]:
    verdicts = {u.page - 1: u for u in result.pages}
    if len(verdicts) != len(result.pages) or set(verdicts) != set(positions):
        raise AiError(M("ai.verdicts_missing"))
    return verdicts


def analyze(
    count: int,
    question: AskFn,
    size: int,
    overlap: int,
    after_window: Callable[[int, Usage], bool] | None = None,
) -> tuple[dict[int, PageVerdict], Usage]:
    """Asks all windows and merges the verdicts. Result: position (0-based) -> verdict.

    In the overlap the verdict of the later window wins, except for its first page: it lacks the page before
    it, so the verdict of the earlier window stays.
    after_window(pages_done, usage_so_far) can abort by returning False (cost limit).
    """
    verdicts: dict[int, PageVerdict] = {}
    usage = Usage()
    for no, positions in enumerate(window(count, size, overlap)):
        result, part_usage = question(positions)
        usage += part_usage
        new = _check(positions, result)
        for position, verdict in new.items():
            if no > 0 and position == positions[0] and position in verdicts:
                continue
            verdicts[position] = verdict
        if after_window and not after_window(positions[-1] + 1, usage) and positions[-1] + 1 < count:
            raise AiError(M("ai.cost_limit_analysis"))
    if verdicts:
        verdicts[0] = verdicts[0].model_copy(update={"starts_new_document": True})
    return verdicts, usage


def page_images(positions: list[int], image_for: Callable[[int], bytes], language: str = DEFAULT) -> list[Part]:
    """The pages of a window as the content of a request: per page the line "Page n" and the image."""
    parts: list[Part] = []
    for position in positions:
        parts.append(TextPart(ai_text(language, "page", n=position + 1)))
        parts.append(ImagePart(image_for(position)))
    return parts


class Asker:
    """AskFn against an AI provider. image_for(position) returns the JPEG of a page."""

    def __init__(
        self,
        provider: Provider,
        effort: str,
        prompt: str,
        image_for: Callable[[int], bytes],
        language: str = DEFAULT,
    ) -> None:
        self._provider = provider
        self._effort = effort
        self._prompt = prompt
        self._image_for = image_for
        self._language = language

    def __call__(self, positions: list[int]) -> tuple[WindowResult, Usage]:
        """Asks the AI about the pages at `positions` (0-based) and returns its verdicts and the usage."""
        parts = page_images(positions, self._image_for, self._language)
        first, last = positions[0] + 1, positions[-1] + 1
        direction = (
            ai_text(self._language, "first_page")
            if positions[0] == 0
            else ai_text(self._language, "not_first_page", first=first)
        )
        parts.append(TextPart(ai_text(self._language, "judge", first=first, last=last, direction=direction)))
        return self._provider.ask(
            self._prompt, parts, WindowResult, f"AI split, pages {first}-{last}", effort=self._effort
        )
