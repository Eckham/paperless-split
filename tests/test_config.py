from __future__ import annotations

import pytest

from app.config import MODEL_PRICES, Settings


def test_cost_by_list_price_of_the_model() -> None:
    haiku = Settings.from_env({})
    assert haiku.model == "claude-haiku-5-5"
    assert haiku.prices == MODEL_PRICES["claude-haiku-5-5"]
    assert haiku.cost_usd(10_000, 1_000) == pytest.approx(0.0015)

    sonnet = Settings.from_env({"SPLIT_MODEL": "claude-sonnet-5-5"})
    assert sonnet.cost_usd(10_000, 1_000) == pytest.approx(0.03)


def test_configured_price_overrides_list_price() -> None:
    s = Settings.from_env({"PRICE_INPUT_USD_PER_MTOK": "3", "PRICE_OUTPUT_USD_PER_MTOK": " "})
    assert s.prices == (3.0, 0.5)
    assert s.cost_usd(1_000_000, 0) == pytest.approx(3.0)


def test_unknown_model_needs_both_prices() -> None:
    with pytest.raises(ValueError, match="No price is known"):
        Settings.from_env({"SPLIT_MODEL": "claude-neu-9"})
    with pytest.raises(ValueError, match="No price is known"):
        Settings.from_env({"SPLIT_MODEL": "claude-neu-9", "PRICE_INPUT_USD_PER_MTOK": "1"})
    s = Settings.from_env(
        {"SPLIT_MODEL": "claude-neu-9", "PRICE_INPUT_USD_PER_MTOK": "1", "PRICE_OUTPUT_USD_PER_MTOK": "5"}
    )
    assert s.cost_usd(1_000_000, 1_000_000) == pytest.approx(6.0)


def test_neutral_defaults() -> None:
    s = Settings.from_env({})
    assert (s.tag_manual, s.tag_auto, s.default_tag_mode) == ("", "", "none")
    assert s.paperless_public_url == s.paperless_base_url and s.paperless_gpt_url == ""
    assert s.allowed_origins == () and s.scanner_url == "" and s.inbox_dir is None
    public = Settings.from_env({"PAPERLESS_PUBLIC_URL": "https://paperless.example.org/"})
    assert public.paperless_public_url == "https://paperless.example.org"
    old = Settings.from_env({"DEFAULT_TAG_MODE": "manuell", "SCAN_COLOR": "grau"})
    assert (old.default_tag_mode, old.scan_color) == ("manual", False)


def test_anthropic_is_the_default_provider() -> None:
    s = Settings.from_env({})
    assert (s.ai_provider, s.model, s.effort) == ("anthropic", "claude-haiku-5-5", "high")
    assert not s.ai_ready and not s.ai_free
    assert Settings.from_env({"ANTHROPIC_API_KEY": "sk-test"}).ai_ready
    with pytest.raises(ValueError, match="AI_PROVIDER must be one of"):
        Settings.from_env({"AI_PROVIDER": "gemini"})


def test_other_providers_need_a_model() -> None:
    for name in ("openai", "ollama"):
        with pytest.raises(ValueError, match="needs a model: set SPLIT_MODEL"):
            Settings.from_env({"AI_PROVIDER": name})


def test_openai_needs_prices_and_sends_no_effort_by_default() -> None:
    env = {"AI_PROVIDER": "OpenAI", "SPLIT_MODEL": "gpt-test"}
    with pytest.raises(ValueError, match="No price is known"):
        Settings.from_env(env)
    env |= {"PRICE_INPUT_USD_PER_MTOK": "0.25", "PRICE_OUTPUT_USD_PER_MTOK": "2"}
    s = Settings.from_env(env)
    assert (s.ai_provider, s.model, s.effort, s.prices) == ("openai", "gpt-test", "", (0.25, 2.0))
    assert not s.ai_ready and not s.ai_free
    assert Settings.from_env(env | {"OPENAI_API_KEY": "sk-test"}).ai_ready
    # A compatible server may need no key, and it may cost nothing
    local = Settings.from_env(
        env
        | {
            "OPENAI_BASE_URL": "http://llm.example.org:1234/v1/",
            "PRICE_INPUT_USD_PER_MTOK": "0",
            "PRICE_OUTPUT_USD_PER_MTOK": "0",
        }
    )
    assert local.ai_ready and local.ai_free and local.openai_base_url == "http://llm.example.org:1234/v1"
    assert Settings.from_env(env | {"SPLIT_EFFORT": "low"}).effort == "low"


def test_ollama_costs_nothing_and_needs_an_address() -> None:
    env = {"AI_PROVIDER": "ollama", "SPLIT_MODEL": "bild:7b"}
    s = Settings.from_env(env)
    assert s.prices == (0.0, 0.0) and s.ai_free and s.cost_usd(1_000_000, 1_000_000) == 0.0
    assert not s.ai_ready and s.ollama_num_ctx == 16384 and s.ai_timeout_s is None
    s = Settings.from_env(
        env | {"OLLAMA_BASE_URL": "http://ollama:11434/", "OLLAMA_NUM_CTX": "32768", "AI_TIMEOUT_SECONDS": "900"}
    )
    assert s.ai_ready and (s.ollama_base_url, s.ollama_num_ctx, s.ai_timeout_s) == ("http://ollama:11434", 32768, 900.0)
    with pytest.raises(ValueError, match="OLLAMA_NUM_CTX"):
        Settings.from_env(env | {"OLLAMA_NUM_CTX": "512"})
    with pytest.raises(ValueError, match="AI_TIMEOUT_SECONDS"):
        Settings.from_env(env | {"AI_TIMEOUT_SECONDS": "3"})
