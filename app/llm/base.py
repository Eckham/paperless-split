"""What every AI provider has in common: the neutral content of a request, usage, errors and the interface.

The AI split (app/ai/splitter.py) and the AI sort (app/ai/sorter.py) only know this module. A provider turns the
neutral parts into the request of its API, asks for a structured answer and translates the errors of its API
into AiError with a message for the user.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

from ..messages import M, Message

# Output limit of a request in tokens, for providers that need one (thinking counts towards it)
MAX_TOKENS = 16000
# What the user can do when an answer of the AI split ends at the output limit
HINT_SPLIT = M("ai.hint_split")
# Timeout of the connection check on the settings page
CHECK_TIMEOUT_S = 15.0
# This many requests may run side by side. Ollama: one model on one machine, requests side by side only wait
# for each other.
CONCURRENCY = {"anthropic": 4, "openai": 4, "ollama": 1}


class AiError(Exception):
    """The analysis failed. The message is meant for the user."""


class ResponseTruncated(AiError):
    """The answer ended at the output limit. Callers that can, ask again smaller or with less effort."""


@dataclass
class Usage:
    """Tokens a request used, input and output. Can be added up with +=."""

    input: int = 0
    output: int = 0

    def __iadd__(self, other: Usage) -> Usage:
        self.input += other.input
        self.output += other.output
        return self


@dataclass(frozen=True)
class TextPart:
    """Text in the user message of a request."""

    text: str


@dataclass(frozen=True)
class ImagePart:
    """A page image (JPEG) in the user message of a request."""

    jpeg: bytes


Part = TextPart | ImagePart


class Provider(Protocol):
    """One AI service with one model. Implementations: anthropic_api, openai_api, ollama_api."""

    name: str  # value of AI_PROVIDER
    model: str
    # Efforts the sort may fall back to when an answer is truncated, ascending. Empty: no such control.
    effort_levels: tuple[str, ...]
    timeout: float  # seconds for one request

    @property
    def label(self) -> Message:
        """Name of the service inside a message ("The … cannot be reached")."""

    @property
    def host(self) -> str:
        """Where the page images go, for the privacy notes: host of the API. Empty: the provider's own service."""

    def ask[T: BaseModel](
        self,
        system: str,
        parts: list[Part],
        response_model: type[T],
        purpose: str,
        *,
        effort: str = "",
        max_tokens: int = MAX_TOKENS,
        timeout: float | None = None,
        hint: Message = HINT_SPLIT,
    ) -> tuple[T, Usage]:
        """One request with a structured answer. Returns (answer, usage).

        Raises AiError with a message for the user, ResponseTruncated if the answer ended at the output limit.
        `purpose` only appears in the log. `effort` empty: the model's default. `hint` extends the message of a
        truncated answer with what the user can do about it. `max_tokens` is only sent by providers that need it.
        """

    def check(self) -> None:
        """Checks that the service is reachable and the model usable. Raises AiError with the reason."""
