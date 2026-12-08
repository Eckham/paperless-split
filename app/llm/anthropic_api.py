"""The Anthropic API: structured answers via client.beta.messages.parse, adaptive thinking with an effort."""

from __future__ import annotations

import base64
import logging

import anthropic
from pydantic import BaseModel, ValidationError

from ..messages import M, Message
from .base import CHECK_TIMEOUT_S, HINT_SPLIT, MAX_TOKENS, AiError, ImagePart, Part, ResponseTruncated, Usage

log = logging.getLogger(__name__)

# Server-side fallback: if a safety filter rejects the request, the API repeats it on the model recommended
# for that. Practically never needed for household documents, but it costs nothing.
# Haiku models have no server-side fallback, the parameter is left out there.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_NO_FALLBACK = ("claude-haiku-",)
TIMEOUT_S = 180.0


def new_client(api_key: str, timeout: float = TIMEOUT_S) -> anthropic.Anthropic:
    """Client with a shorter timeout than the default of 10 minutes.

    The SDK retries 429, 5xx and connection errors itself.
    """
    return anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)


def content(parts: list[Part]) -> list[dict]:
    """The neutral parts as content blocks of a user message."""
    blocks: list[dict] = []
    for part in parts:
        if isinstance(part, ImagePart):
            data = base64.standard_b64encode(part.jpeg).decode("ascii")
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
        else:
            blocks.append({"type": "text", "text": part.text})
    return blocks


class AnthropicProvider:
    """Provider for the Anthropic API (Claude models)."""

    name = "anthropic"
    effort_levels = ("low", "medium", "high", "xhigh", "max")
    host = ""

    def __init__(
        self, api_key: str, model: str, timeout: float = TIMEOUT_S, client: anthropic.Anthropic | None = None
    ) -> None:
        self.model = model
        self.timeout = timeout
        self._client = client or new_client(api_key, timeout)

    @property
    def label(self) -> Message:
        """Name of the service inside a message."""
        return M("ai.provider.anthropic")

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
        """One request with a structured answer, see Provider.ask."""
        client = self._client.with_options(timeout=timeout) if timeout else self._client
        options: dict = {}
        if effort:
            options["output_config"] = {"effort": effort}
        if not self.model.startswith(_NO_FALLBACK):
            options.update(betas=[_FALLBACK_BETA], fallbacks="default")
        try:
            reply = client.beta.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                thinking={"type": "adaptive"},
                messages=[{"role": "user", "content": content(parts)}],
                output_format=response_model,
                **options,
            )
        except ValidationError as error:
            # The SDK already parses the answer as JSON here: if it breaks off at the output limit, parsing fails
            log.warning("%s: answer truncated or unreadable (output limit %s tokens)", purpose, max_tokens)
            raise ResponseTruncated(M("ai.truncated_or_unreadable", hint=hint)) from error
        except anthropic.APIError as error:
            raise self._translate(error) from error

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

    def check(self) -> None:
        """Checks that the API key works and the model exists, see Provider.check."""
        try:
            self._client.with_options(timeout=CHECK_TIMEOUT_S, max_retries=0).models.retrieve(self.model)
        except anthropic.APIError as error:
            raise self._translate(error) from error

    def _translate(self, error: anthropic.APIError) -> AiError:
        """An error of the SDK as AiError with a message for the user."""
        label = self.label
        if isinstance(error, anthropic.AuthenticationError):
            return AiError(M("ai.key_invalid", provider=label))
        if isinstance(error, anthropic.PermissionDeniedError):
            return AiError(M("ai.no_permission", provider=label))
        if isinstance(error, anthropic.NotFoundError):
            return AiError(M("ai.model_missing", model=self.model))
        if isinstance(error, anthropic.RateLimitError):
            return AiError(M("ai.rate_limit", provider=label))
        if isinstance(error, anthropic.BadRequestError):
            return AiError(M("ai.request_rejected", provider=label, message=error.message))
        if isinstance(error, anthropic.APIStatusError):
            return AiError(M("ai.http", provider=label, status=error.status_code))
        if isinstance(error, anthropic.APITimeoutError):
            return AiError(M("ai.timeout", provider=label))
        if isinstance(error, anthropic.APIConnectionError):
            return AiError(M("ai.unreachable", provider=label))
        return AiError(M("ai.unreachable", provider=label))
