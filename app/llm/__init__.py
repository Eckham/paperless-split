"""AI providers. `create` builds the one the settings name (AI_PROVIDER)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..config import AI_ACCESS
from ..messages import M, Message
from .base import CONCURRENCY, AiError, ImagePart, Part, Provider, ResponseTruncated, TextPart, Usage

if TYPE_CHECKING:
    from ..config import Settings

__all__ = [
    "AiError",
    "ImagePart",
    "Part",
    "Provider",
    "ResponseTruncated",
    "TextPart",
    "Usage",
    "concurrency",
    "create",
    "not_configured",
]


def concurrency(settings: Settings) -> int:
    """This many requests to the provider may run side by side."""
    return CONCURRENCY[settings.ai_provider]


def not_configured(settings: Settings) -> Message:
    """The message for a provider that lacks its key or address (Settings.ai_ready is false)."""
    variable = AI_ACCESS[settings.ai_provider]
    label = M(f"ai.provider.{settings.ai_provider}")
    return M("ai.no_address" if settings.ai_provider == "ollama" else "ai.no_key", provider=label, variable=variable)


def create(settings: Settings) -> Provider:
    """The provider for these settings. The SDK of a provider is only imported when it is used."""
    if settings.ai_provider == "openai":
        from .openai_api import TIMEOUT_S, OpenAIProvider

        return OpenAIProvider(
            settings.openai_api_key, settings.model, settings.openai_base_url, settings.ai_timeout_s or TIMEOUT_S
        )
    if settings.ai_provider == "ollama":
        from .ollama_api import TIMEOUT_S, OllamaProvider

        return OllamaProvider(
            settings.ollama_base_url, settings.model, settings.ollama_num_ctx, settings.ai_timeout_s or TIMEOUT_S
        )
    from .anthropic_api import TIMEOUT_S, AnthropicProvider

    return AnthropicProvider(settings.anthropic_api_key, settings.model, settings.ai_timeout_s or TIMEOUT_S)
