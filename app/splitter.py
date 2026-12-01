"""AI split: the model judges for every page whether a new document begins.

The batch is asked in overlapping windows so that every request stays small. The window logic is separate from
the API (AskFn), so it can be tested without a network.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import anthropic
from pydantic import BaseModel, ValidationError

from .ai_texts import ai_text
from .messages import DEFAULT, M, Message
from .models import Confidence

log = logging.getLogger(__name__)

# Server-side fallback: if a safety filter rejects the request, the API repeats it on the model recommended
# for that. Practically never needed for household documents, but it costs nothing.
# Haiku models have no server-side fallback, the parameter is left out there.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_NO_FALLBACK = ("claude-haiku-",)
_MAX_TOKENS = 16000
HINT_SPLIT = M("ai.hint_split")


class AiError(Exception):
    """The analysis failed. The message is meant for the user."""


class ResponseTruncated(AiError):
    """The answer ended at the output limit. Callers that can, ask again smaller or with less effort."""


class PageVerdict(BaseModel):
    page: int
    starts_new_document: bool
    confidence: Confidence
    reason: str
    blank_or_separator: bool
    title: str


class WindowResult(BaseModel):
    pages: list[PageVerdict]


@dataclass
class Usage:
    input: int = 0
    output: int = 0

    def __iadd__(self, other: Usage) -> Usage:
        self.input += other.input
        self.output += other.output
        return self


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


def ask_model(
    client: anthropic.Anthropic,
    model: str,
    effort: str,
    system: str,
    content: list[dict],
    response_model: type[BaseModel],
    purpose: str,
    max_tokens: int = _MAX_TOKENS,
    hint: Message = HINT_SPLIT,
):
    """One request to the Anthropic API with a structured answer. Returns (answer, usage).

    Translates API errors into AiError with a message for the user. `purpose` only appears in the log.
    `hint` extends the message of a truncated answer with what the user can do about it.
    Shared by the AI split and the AI sort (app/sorter.py).
    """
    fallback: dict = {}
    if not model.startswith(_NO_FALLBACK):
        fallback = {"betas": [_FALLBACK_BETA], "fallbacks": "default"}
    try:
        reply = client.beta.messages.parse(
            model=model,
            max_tokens=max_tokens,
            system=system,
            thinking={"type": "adaptive"},
            output_config={"effort": effort},
            messages=[{"role": "user", "content": content}],
            output_format=response_model,
            **fallback,
        )
    except ValidationError as error:
        # The SDK already parses the answer as JSON here: if it breaks off at the output limit, parsing fails
        log.warning("%s: answer truncated or unreadable (output limit %s tokens)", purpose, max_tokens)
        raise ResponseTruncated(M("ai.truncated_or_unreadable", hint=hint)) from error
    except anthropic.AuthenticationError as error:
        raise AiError(M("ai.key_invalid")) from error
    except anthropic.PermissionDeniedError as error:
        raise AiError(M("ai.no_permission")) from error
    except anthropic.NotFoundError as error:
        raise AiError(M("ai.model_missing", model=model)) from error
    except anthropic.RateLimitError as error:
        raise AiError(M("ai.rate_limit")) from error
    except anthropic.BadRequestError as error:
        raise AiError(M("ai.request_rejected", message=error.message)) from error
    except anthropic.APIStatusError as error:
        raise AiError(M("ai.http", status=error.status_code)) from error
    except anthropic.APITimeoutError as error:
        raise AiError(M("ai.timeout")) from error
    except anthropic.APIConnectionError as error:
        raise AiError(M("ai.unreachable")) from error

    usage = Usage(reply.usage.input_tokens, reply.usage.output_tokens)
    log.info(
        "%s: %s input tokens, %s output tokens, stop_reason=%s, request %s",
        purpose,
        usage.input,
        usage.output,
        reply.stop_reason,
        reply._request_id,
    )
    if reply.stop_reason == "refusal":
        raise AiError(M("ai.refused"))
    if reply.stop_reason == "max_tokens":
        raise ResponseTruncated(M("ai.truncated", hint=hint))
    if reply.parsed_output is None:
        raise AiError(M("ai.no_answer"))
    return reply.parsed_output, usage


def page_images(positions: list[int], image_for: Callable[[int], bytes], language: str = DEFAULT) -> list[dict]:
    """The pages of a window as the content of a request: per page the line "Page n" and the image."""
    content: list[dict] = []
    for position in positions:
        content.append({"type": "text", "text": ai_text(language, "page", n=position + 1)})
        data = base64.standard_b64encode(image_for(position)).decode("ascii")
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    return content


class AnthropicAsker:
    """AskFn against the Anthropic API. image_for(position) returns the JPEG of a page."""

    def __init__(
        self,
        client: anthropic.Anthropic,
        model: str,
        effort: str,
        prompt: str,
        image_for: Callable[[int], bytes],
        language: str = DEFAULT,
    ) -> None:
        self._client = client
        self._model = model
        self._effort = effort
        self._prompt = prompt
        self._image_for = image_for
        self._language = language

    def __call__(self, positions: list[int]) -> tuple[WindowResult, Usage]:
        content = page_images(positions, self._image_for, self._language)
        first, last = positions[0] + 1, positions[-1] + 1
        direction = (
            ai_text(self._language, "first_page")
            if positions[0] == 0
            else ai_text(self._language, "not_first_page", first=first)
        )
        job = ai_text(self._language, "judge", first=first, last=last, direction=direction)
        content.append({"type": "text", "text": job})
        return ask_model(
            self._client,
            self._model,
            self._effort,
            self._prompt,
            content,
            WindowResult,
            f"KI-Fenster {first}-{last}",
        )


def new_client(api_key: str) -> anthropic.Anthropic:
    """Client with a shorter timeout than the default of 10 minutes.

    The SDK retries 429, 5xx and connection errors itself.
    """
    return anthropic.Anthropic(api_key=api_key, timeout=180.0, max_retries=2)
