"""Settings of the service, read from environment variables (see docker-compose.yml and .env.example)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .imaging.contrast import MIN_GAIN
from .locales import LANGUAGES as LANGUAGE_FOLDERS
from .locales import REFERENCE
from .locales import ROOT as LOCALES_ROOT
from .messages import DEFAULT, LANGUAGES

TAG_MODES = ("manual", "auto", "none")
SCAN_DPI = (200, 300)
SCAN_COLORS = ("color", "gray")
# Values from before the identifiers became English stay valid
OLD_VALUES = {"farbe": "color", "grau": "gray", "manuell": "manual", "kein": "none"}

AI_PROVIDERS = ("anthropic", "openai", "ollama")
# Variable whose absence leaves a provider without access: the key, for Ollama the address of the server
AI_ACCESS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "ollama": "OLLAMA_BASE_URL"}
OPENAI_HOST = "api.openai.com"  # host of the OpenAI API itself, as opposed to a compatible server
ANTHROPIC_MODEL = "claude-haiku-5-5"
ANTHROPIC_EFFORT = "high"

# List prices of the Anthropic API in USD per million tokens (input, output), as of 2026-11.
# Haiku 5.5: applies to requests up to 100,000 tokens; a window of the AI split stays far below that.
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}


def _bool(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "ja", "enabled", "on")


@dataclass(frozen=True)
class Settings:
    """Settings of the service.

    The defaults here apply when a variable is not set; from_env reads the environment.
    See docs/configuration.md for the meaning of each variable.
    """

    data_dir: Path = Path("/data")
    # Prompts per language: <prompt_dir>/<language>/<name>.md (see prompt). Names: split_prompt (AI split),
    # sort_profile_prompt and sort_order_prompt (AI sort, app/ai/sorter.py). Built in: the language folders.
    prompt_dir: Path = LOCALES_ROOT
    # Language for batches without a browser (inbox folder): AI reasons and stored messages
    default_language: str = DEFAULT

    # Paperless
    paperless_base_url: str = "http://paperless:8000"
    paperless_public_url: str = ""  # address for links in the browser; empty = paperless_base_url
    paperless_api_token: str = ""
    paperless_gpt_url: str = ""  # link after the import, empty = no link
    # Optional tags for a classifier such as paperless-gpt; without them documents are imported untagged
    tag_manual: str = ""
    tag_auto: str = ""
    default_tag_mode: str = "none"
    note_enabled: bool = True

    # AI split and AI sort. ai_provider: one of AI_PROVIDERS (see app/llm).
    ai_provider: str = "anthropic"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""  # empty = the OpenAI API; otherwise a server that speaks its Chat Completions dialect
    ollama_base_url: str = ""
    ollama_num_ctx: int = 16384  # context size in tokens the Ollama server is asked for
    ai_timeout_s: float | None = None  # seconds per request. None = default of the provider
    # Empty = for Anthropic the defaults ANTHROPIC_MODEL and ANTHROPIC_EFFORT. The other providers have no
    # default model (it would go stale), and an empty effort there means: leave it to the model.
    model: str = ""
    effort: str = ""
    window: int = 20
    overlap: int = 2
    image_px: int = 1000
    cost_limit_usd: float = 2.0
    # USD per million tokens. None = list price of the model from MODEL_PRICES
    price_input: float | None = None
    price_output: float | None = None
    blank_threshold: float = 0.005

    # Scanner (eSCL/AirScan). Without an address the scan function is hidden.
    scanner_url: str = ""
    scan_dpi: int = 300
    scan_color: bool = True

    # Inbox folder: PDFs a document scanner drops via SMB. Without a folder the watcher is off.
    inbox_dir: Path | None = None
    inbox_settle_s: float = 10.0  # a file must be unchanged for this long before it is taken
    inbox_share: str = ""  # address of the share, only shown in the settings

    # Deskew pages scanned at an angle (without AI, see app/imaging/skew.py): range of the skew in degrees
    deskew: bool = True
    deskew_min: float = 0.3
    deskew_max: float = 5.0

    # Raise the contrast of faint pages (without AI, see app/imaging/contrast.py). contrast_min: the print must be
    # able to become at least this much darker for a page to count as faint.
    contrast: bool = True
    contrast_min: float = MIN_GAIN

    # Operation
    retention_days: int = 30
    max_upload_mb: int = 500
    max_pages: int = 400
    # Origins that may send writing requests. Empty = only the origin the page itself was loaded from.
    allowed_origins: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.paperless_public_url:
            object.__setattr__(self, "paperless_public_url", self.paperless_base_url)
        if self.ai_provider not in AI_PROVIDERS:
            raise ValueError(f"AI_PROVIDER must be one of {AI_PROVIDERS}, but is {self.ai_provider!r}")
        if self.ai_provider == "anthropic":
            object.__setattr__(self, "model", self.model or ANTHROPIC_MODEL)
            object.__setattr__(self, "effort", self.effort or ANTHROPIC_EFFORT)
        elif not self.model:
            raise ValueError(f"AI_PROVIDER={self.ai_provider} needs a model: set SPLIT_MODEL")
        if self.ai_provider == "ollama":
            # A local model costs nothing per request
            object.__setattr__(self, "price_input", self.price_input or 0.0)
            object.__setattr__(self, "price_output", self.price_output or 0.0)
        elif self.model not in MODEL_PRICES and (self.price_input is None or self.price_output is None):
            raise ValueError(
                f"No price is known for the model {self.model!r}: set PRICE_INPUT_USD_PER_MTOK and "
                "PRICE_OUTPUT_USD_PER_MTOK (0 if it costs nothing)"
            )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Reads the settings from environment variables.

        Args:
            env: Variables to read instead of os.environ (for tests).

        Raises:
            ValueError: A variable has a value the service cannot use.
        """
        e = os.environ if env is None else env
        d = cls()

        def text(name: str, default: str) -> str:
            return e.get(name, "").strip() or default

        def price(name: str) -> float | None:
            value = e.get(name, "").strip()
            return float(value) if value else None

        tag_mode = text("DEFAULT_TAG_MODE", d.default_tag_mode).lower()
        tag_mode = OLD_VALUES.get(tag_mode, tag_mode)
        if tag_mode not in TAG_MODES:
            raise ValueError(f"DEFAULT_TAG_MODE must be one of {TAG_MODES}, but is {tag_mode!r}")
        window = int(text("SPLIT_WINDOW", str(d.window)))
        overlap = int(text("SPLIT_OVERLAP", str(d.overlap)))
        if window < 2 or not 1 <= overlap < window:
            raise ValueError("SPLIT_WINDOW must be at least 2 and SPLIT_OVERLAP between 1 and SPLIT_WINDOW - 1")

        scan_dpi = int(text("SCAN_DPI", str(d.scan_dpi)))
        if scan_dpi not in SCAN_DPI:
            raise ValueError(f"SCAN_DPI must be one of {SCAN_DPI}, but is {scan_dpi}")
        scan_color = text("SCAN_COLOR", "color" if d.scan_color else "gray").lower()
        scan_color = OLD_VALUES.get(scan_color, scan_color)
        if scan_color not in SCAN_COLORS:
            raise ValueError(f"SCAN_COLOR must be one of {SCAN_COLORS}, but is {scan_color!r}")

        default_language = text("DEFAULT_LANGUAGE", d.default_language).lower()
        if default_language not in LANGUAGES:
            raise ValueError(f"DEFAULT_LANGUAGE must be one of {LANGUAGES}, but is {default_language!r}")

        inbox_dir = e.get("INBOX_DIR", "").strip()
        inbox_settle_s = float(text("INBOX_SETTLE_SECONDS", str(d.inbox_settle_s)))
        if inbox_settle_s < 1:
            raise ValueError("INBOX_SETTLE_SECONDS must be at least 1")

        deskew_min = float(text("DESKEW_MIN_DEG", str(d.deskew_min)))
        deskew_max = float(text("DESKEW_MAX_DEG", str(d.deskew_max)))
        if not 0.1 <= deskew_min <= deskew_max <= 15:
            raise ValueError("DESKEW_MIN_DEG and DESKEW_MAX_DEG must be between 0.1 and 15, minimum first")

        ollama_num_ctx = int(text("OLLAMA_NUM_CTX", str(d.ollama_num_ctx)))
        if ollama_num_ctx < 2048:
            raise ValueError("OLLAMA_NUM_CTX must be at least 2048")
        ai_timeout = e.get("AI_TIMEOUT_SECONDS", "").strip()
        if ai_timeout and float(ai_timeout) < 10:
            raise ValueError("AI_TIMEOUT_SECONDS must be at least 10")

        contrast_min = float(text("CONTRAST_MIN_GAIN", str(d.contrast_min)))
        if not 1.1 <= contrast_min <= 5:
            raise ValueError("CONTRAST_MIN_GAIN must be between 1.1 and 5")

        return cls(
            data_dir=Path(text("DATA_DIR", str(d.data_dir))),
            prompt_dir=Path(text("PROMPT_DIR", str(d.prompt_dir))),
            default_language=default_language,
            paperless_base_url=text("PAPERLESS_BASE_URL", d.paperless_base_url).rstrip("/"),
            paperless_public_url=e.get("PAPERLESS_PUBLIC_URL", "").strip().rstrip("/"),
            paperless_api_token=text("PAPERLESS_API_TOKEN", ""),
            paperless_gpt_url=e.get("PAPERLESS_GPT_URL", d.paperless_gpt_url).strip().rstrip("/"),
            tag_manual=e.get("TAG_MANUAL", d.tag_manual).strip(),
            tag_auto=e.get("TAG_AUTO", d.tag_auto).strip(),
            default_tag_mode=tag_mode,
            note_enabled=_bool(text("NOTE_ENABLED", "true")),
            ai_provider=text("AI_PROVIDER", d.ai_provider).lower(),
            anthropic_api_key=text("ANTHROPIC_API_KEY", ""),
            openai_api_key=text("OPENAI_API_KEY", ""),
            openai_base_url=text("OPENAI_BASE_URL", "").rstrip("/"),
            ollama_base_url=text("OLLAMA_BASE_URL", "").rstrip("/"),
            ollama_num_ctx=ollama_num_ctx,
            ai_timeout_s=float(ai_timeout) if ai_timeout else None,
            model=text("SPLIT_MODEL", ""),
            effort=text("SPLIT_EFFORT", ""),
            window=window,
            overlap=overlap,
            image_px=int(text("SPLIT_IMAGE_PX", str(d.image_px))),
            cost_limit_usd=float(text("SPLIT_MAX_COST_USD", str(d.cost_limit_usd))),
            price_input=price("PRICE_INPUT_USD_PER_MTOK"),
            price_output=price("PRICE_OUTPUT_USD_PER_MTOK"),
            blank_threshold=float(text("BLANK_THRESHOLD", str(d.blank_threshold))),
            scanner_url=e.get("SCANNER_URL", d.scanner_url).strip().rstrip("/"),
            scan_dpi=scan_dpi,
            scan_color=scan_color == "color",
            inbox_dir=Path(inbox_dir) if inbox_dir else None,
            inbox_settle_s=inbox_settle_s,
            inbox_share=e.get("INBOX_SHARE", "").strip(),
            deskew=_bool(text("DESKEW", "true" if d.deskew else "false")),
            deskew_min=deskew_min,
            deskew_max=deskew_max,
            contrast=_bool(text("CONTRAST", "true" if d.contrast else "false")),
            contrast_min=contrast_min,
            retention_days=int(text("RETENTION_DAYS", str(d.retention_days))),
            max_upload_mb=int(text("MAX_UPLOAD_MB", str(d.max_upload_mb))),
            max_pages=int(text("MAX_PAGES", str(d.max_pages))),
            allowed_origins=tuple(
                o.strip().rstrip("/")
                for o in text("ALLOWED_ORIGINS", ",".join(d.allowed_origins)).split(",")
                if o.strip()
            ),
        )

    def prompt(self, name: str, language: str) -> str:
        """Text of the prompt `name` in the language.

        If the language has no such file, the English one applies, then that of the default language. Titles are
        always requested in the language of the instance (placeholders {title_language} and {title_examples}),
        because they end up in Paperless.
        """
        tried = dict.fromkeys((language, REFERENCE, self.default_language, DEFAULT))
        found = next((c for c in tried if (self.prompt_dir / c / f"{name}.md").is_file()), language)
        file = self.prompt_dir / found / f"{name}.md"
        folder = LANGUAGE_FOLDERS.get(found, LANGUAGE_FOLDERS[REFERENCE])
        examples = LANGUAGE_FOLDERS.get(self.default_language, LANGUAGE_FOLDERS[REFERENCE]).title_examples
        return (
            file.read_text(encoding="utf-8")
            .replace("{title_language}", folder.name_of(self.default_language))
            .replace("{title_examples}", examples)
        )

    @property
    def ai_ready(self) -> bool:
        """Whether the provider has what it needs to be asked at all (see AI_ACCESS).

        A compatible server behind OPENAI_BASE_URL may need no key.
        """
        if self.ai_provider == "openai":
            return bool(self.openai_api_key or self.openai_base_url)
        if self.ai_provider == "ollama":
            return bool(self.ollama_base_url)
        return bool(self.anthropic_api_key)

    @property
    def ai_free(self) -> bool:
        """The model costs nothing per request: no amounts are shown and the cost limit never applies."""
        return self.prices == (0.0, 0.0)

    @property
    def prices(self) -> tuple[float, float]:
        """Price for input and output in USD per million tokens: the configured value, else the model's list price."""
        listing = MODEL_PRICES.get(self.model, (0.0, 0.0))
        return (
            listing[0] if self.price_input is None else self.price_input,
            listing[1] if self.price_output is None else self.price_output,
        )

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        """Cost of a request from the token counts of the API response."""
        payload, output = self.prices
        return (input_tokens * payload + output_tokens * output) / 1_000_000
