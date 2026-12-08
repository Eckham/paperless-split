"""Ollama, via its own API (/api/chat), not its OpenAI-compatible one.

Only the native API takes the context size (options.num_ctx). The default of an Ollama server is far too small
for page images, and a prompt that does not fit is cut off without an error. Structured answers come from
`format` with the JSON schema of the answer model.
"""

from __future__ import annotations

import base64
import logging
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

from ..messages import M, Message
from .base import CHECK_TIMEOUT_S, HINT_SPLIT, MAX_TOKENS, AiError, ImagePart, Part, ResponseTruncated, Usage

log = logging.getLogger(__name__)

# A local model is slow, and the first request also loads it
TIMEOUT_S = 600.0
NUM_CTX = 16384
# Values of SPLIT_EFFORT that switch thinking off or on; every other value is passed on as the level
_THINK = {"none": False, "off": False, "false": False, "on": True, "true": True}


def messages(system: str, parts: list[Part]) -> list[dict]:
    """The neutral parts as messages: one user message per text, with the images that follow it.

    Ollama attaches images to a message as a whole, not between pieces of text. For the model to know which
    image is which page, "Page n" and its image therefore travel as one message each.
    """
    result: list[dict] = [{"role": "system", "content": system}]
    for part in parts:
        if isinstance(part, ImagePart):
            if result[-1]["role"] != "user":
                result.append({"role": "user", "content": ""})
            data = base64.standard_b64encode(part.jpeg).decode("ascii")
            result[-1].setdefault("images", []).append(data)
        else:
            result.append({"role": "user", "content": part.text})
    return result


class OllamaProvider:
    """Provider for an Ollama server with a vision model (experimental)."""

    name = "ollama"
    effort_levels = ("low", "medium", "high")

    def __init__(
        self,
        base_url: str,
        model: str,
        num_ctx: int = NUM_CTX,
        timeout: float = TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.host = urlsplit(base_url).netloc
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)

    @property
    def label(self) -> Message:
        """Name of the service inside a message."""
        return M("ai.provider.ollama")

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
        body: dict = {
            "model": self.model,
            "messages": messages(system, parts),
            "stream": False,
            "format": response_model.model_json_schema(),
            "options": {"num_ctx": self.num_ctx, "temperature": 0},
        }
        if effort:
            body["think"] = _THINK.get(effort.lower(), effort)
        data = self._post("/api/chat", body, timeout or self.timeout)

        usage = Usage(int(data.get("prompt_eval_count") or 0), int(data.get("eval_count") or 0))
        reason = data.get("done_reason")
        log.info("%s: %s input tokens, %s output tokens, done_reason=%s", purpose, usage.input, usage.output, reason)
        if usage.input + usage.output >= self.num_ctx:
            log.warning(
                "%s: the context of %s tokens is full, the model may not have seen everything. "
                "Raise OLLAMA_NUM_CTX or lower SPLIT_WINDOW.",
                purpose,
                self.num_ctx,
            )
        if reason == "length":
            raise ResponseTruncated(M("ai.truncated", hint=hint))
        text = (data.get("message") or {}).get("content") or ""
        if not text.strip():
            raise AiError(M("ai.no_answer"))
        try:
            return response_model.model_validate_json(text), usage
        except ValidationError as error:
            log.warning("%s: answer does not have the requested form", purpose)
            raise AiError(M("ai.unreadable")) from error

    def check(self) -> None:
        """Checks that the server is reachable and has the model, see Provider.check."""
        data = self._post("/api/show", {"model": self.model}, CHECK_TIMEOUT_S)
        capabilities = data.get("capabilities")
        # Older servers do not report capabilities: then the first analysis shows whether the model sees images
        if isinstance(capabilities, list) and "vision" not in capabilities:
            raise AiError(M("ai.no_vision", model=self.model))

    def _post(self, path: str, body: dict, timeout: float) -> dict:
        label = self.label
        try:
            reply = self._client.post(path, json=body, timeout=timeout)
        except httpx.TimeoutException as error:
            raise AiError(M("ai.timeout", provider=label)) from error
        except httpx.HTTPError as error:
            raise AiError(M("ai.unreachable", provider=label)) from error
        if reply.status_code == 404:
            raise AiError(M("ai.model_missing", model=self.model))
        if reply.status_code >= 400:
            if reply.status_code == 400:
                raise AiError(M("ai.request_rejected", provider=label, message=_error_text(reply)))
            raise AiError(M("ai.http", provider=label, status=reply.status_code))
        try:
            data = reply.json()
        except ValueError as error:
            raise AiError(M("ai.no_answer")) from error
        return data if isinstance(data, dict) else {}


def _error_text(reply: httpx.Response) -> str:
    """The error message of the server, shortened; its body is {"error": "..."}."""
    try:
        text = str(reply.json().get("error", ""))
    except (ValueError, AttributeError):
        text = reply.text
    return text.strip()[:300]
