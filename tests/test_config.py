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
