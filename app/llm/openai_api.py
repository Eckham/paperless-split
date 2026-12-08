"""The OpenAI API and every server that speaks its Chat Completions dialect (OPENAI_BASE_URL).

Structured answers via client.chat.completions.parse(response_format=<pydantic model>): the SDK sends the JSON
schema of the model and parses the answer. No output limit is sent: compatible servers and older models reject
values they do not know, and the default is the maximum of the model.
"""

from __future__ import annotations

import base64
import logging
from urllib.parse import urlsplit

import openai
from pydantic import BaseModel, ValidationError

from ..config import OPENAI_HOST
from ..messages import M, Message
from .base import CHECK_TIMEOUT_S, HINT_SPLIT, MAX_TOKENS, AiError, ImagePart, Part, ResponseTruncated, Usage

log = logging.getLogger(__name__)

TIMEOUT_S = 180.0
# Local servers take any key, but the SDK insists on one
_NO_KEY = "none"


def new_client(api_key: str, base_url: str = "", timeout: float = TIMEOUT_S) -> openai.OpenAI:
    """Client for the OpenAI API or, with a base URL, for a compatible server. The SDK retries 429 and 5xx."""
    return openai.OpenAI(api_key=api_key or _NO_KEY, base_url=base_url or None, timeout=timeout, max_retries=2)


def content(parts: list[Part]) -> list[dict]:
    """The neutral parts as content parts of a user message; images as data URLs."""
    blocks: list[dict] = []
    for part in parts:
        if isinstance(part, ImagePart):
            data = base64.standard_b64encode(part.jpeg).decode("ascii")
            blocks.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
        else:
            blocks.append({"type": "text", "text": part.text})
    return blocks


class OpenAIProvider:
    """Provider for the OpenAI API or a compatible server (experimental)."""

    name = "openai"
    # Models without reasoning reject the parameter, so it is only sent when SPLIT_EFFORT is set
    effort_levels = ("low", "medium", "high")

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "",
        timeout: float = TIMEOUT_S,
        client: openai.OpenAI | None = None,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.host = urlsplit(base_url).netloc if base_url else OPENAI_HOST
        self._client = client or new_client(api_key, base_url, timeout)

    @property
    def label(self) -> Message:
        """Name of the service inside a message: OpenAI itself or the host of a compatible server."""
        if self.host == OPENAI_HOST:
            return M("ai.provider.openai")
        return M("ai.provider.compatible", host=self.host)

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
        options: dict = {"reasoning_effort": effort} if effort else {}
        try:
            reply = client.chat.completions.parse(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": content(parts)}],
                response_format=response_model,
                **options,
            )
        except openai.LengthFinishReasonError as error:
            log.warning("%s: answer truncated at the output limit of the model", purpose)
            raise ResponseTruncated(M("ai.truncated", hint=hint)) from error
        except openai.ContentFilterFinishReasonError as error:
            raise AiError(M("ai.refused")) from error
        except ValidationError as error:
            # A server that does not enforce the schema answered with something else
            log.warning("%s: answer does not have the requested form", purpose)
            raise AiError(M("ai.unreadable")) from error
        except openai.APIError as error:
            raise self._translate(error) from error

        usage = Usage()
        if reply.usage:
            usage = Usage(reply.usage.prompt_tokens or 0, reply.usage.completion_tokens or 0)
        if not reply.choices:
            raise AiError(M("ai.no_answer"))
        choice = reply.choices[0]
        log.info(
            "%s: %s input tokens, %s output tokens, finish_reason=%s, request %s",
            purpose,
            usage.input,
            usage.output,
            choice.finish_reason,
            getattr(reply, "_request_id", None),
        )
        if getattr(choice.message, "refusal", None) or choice.finish_reason == "content_filter":
            raise AiError(M("ai.refused"))
        if choice.finish_reason == "length":
            raise ResponseTruncated(M("ai.truncated", hint=hint))
        if choice.message.parsed is None:
            raise AiError(M("ai.no_answer"))
        return choice.message.parsed, usage

    def check(self) -> None:
        """Checks that the service is reachable and has the model, see Provider.check."""
        client = self._client.with_options(timeout=CHECK_TIMEOUT_S, max_retries=0)
        try:
            try:
                client.models.retrieve(self.model)
            except openai.NotFoundError:
                # Some compatible servers only offer the list of models
                if not any(model.id == self.model for model in client.models.list()):
                    raise
        except openai.APIError as error:
            raise self._translate(error) from error

    def _translate(self, error: openai.APIError) -> AiError:
        """An error of the SDK as AiError with a message for the user."""
        label = self.label
        if isinstance(error, openai.AuthenticationError):
            return AiError(M("ai.key_invalid", provider=label))
        if isinstance(error, openai.PermissionDeniedError):
            return AiError(M("ai.no_permission", provider=label))
        if isinstance(error, openai.NotFoundError):
            return AiError(M("ai.model_missing", model=self.model))
        if isinstance(error, openai.RateLimitError):
            return AiError(M("ai.rate_limit", provider=label))
        if isinstance(error, openai.BadRequestError):
            return AiError(M("ai.request_rejected", provider=label, message=error.message))
        if isinstance(error, openai.APIStatusError):
            return AiError(M("ai.http", provider=label, status=error.status_code))
        if isinstance(error, openai.APITimeoutError):
            return AiError(M("ai.timeout", provider=label))
        return AiError(M("ai.unreachable", provider=label))
