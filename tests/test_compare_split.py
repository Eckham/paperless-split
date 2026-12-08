from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

import pytest

from app.ai.splitter import PageVerdict
from app.config import Settings
from app.models import REASON_BLANK, REASON_SEPARATOR, Batch, Page

# tools/ is not a package: the script is loaded by its path
_SPEC = importlib.util.spec_from_file_location(
    "compare_split", Path(__file__).resolve().parent.parent / "tools" / "compare_split.py"
)
compare_split = importlib.util.module_from_spec(_SPEC)
sys.modules["compare_split"] = compare_split  # dataclass looks the module up there
_SPEC.loader.exec_module(compare_split)


def verdict(page: int, doc_start: bool = False, separator: bool = False) -> PageVerdict:
    return PageVerdict(
        page=page,
        starts_new_document=doc_start,
        confidence="high",
        reason="",
        blank_or_separator=separator,
        title="Dok" if doc_start else "",
    )


def confirmed() -> Batch:
    """Six pages: page 2 is a blank page, confirmed documents start on 1, 4 and 6."""
    pages = [
        Page(id=1, doc_start=True),
        Page(id=2, removed=True, removed_reason=REASON_BLANK),
        Page(id=3),
        Page(id=4, doc_start=True),
        Page(id=5),
        Page(id=6, doc_start=True),
    ]
    return Batch(id="0123456789ab", name="Test", mode="single", created=datetime(2026, 11, 27), pages=pages)


def test_candidates_without_blank_pages_with_separator_sheets() -> None:
    batch = confirmed()
    batch.pages[4].removed = True
    batch.pages[4].removed_reason = REASON_SEPARATOR
    assert compare_split.candidates(batch) == [1, 3, 4, 5, 6]
    assert batch.pages[4].removed  # the original stays unchanged


def test_evaluate_hits_and_deviations() -> None:
    batch = confirmed()
    # Positions 0..4 stand for the pages 1, 3, 4, 5, 6
    exact = {
        0: verdict(1, doc_start=True),
        1: verdict(2),
        2: verdict(3, doc_start=True),
        3: verdict(4),
        4: verdict(5, doc_start=True),
    }
    a = compare_split.evaluate(batch, exact)
    assert (a.pages, a.boundaries, a.missed, a.too_many, a.separator_differs) == (5, 2, [], [], [])

    off_target = {
        0: verdict(1, doc_start=True),
        1: verdict(2, doc_start=True),
        2: verdict(3),
        3: verdict(4),
        4: verdict(5, doc_start=True),
    }
    a = compare_split.evaluate(batch, off_target)
    assert (a.boundaries, a.missed, a.too_many) == (2, [4], [3])


def test_evaluate_separator_only_seen_by_the_ai() -> None:
    batch = confirmed()
    # The AI takes page 5 for a separator sheet, in the review it stayed in the document
    verdicts = {
        0: verdict(1, doc_start=True),
        1: verdict(2),
        2: verdict(3, doc_start=True),
        3: verdict(4, separator=True),
        4: verdict(5),
    }
    a = compare_split.evaluate(batch, verdicts)
    assert a.separator_differs == [5]
    assert a.missed == [6]


def test_setting_parses_parts_and_takes_list_prices() -> None:
    base = Settings(model="claude-sonnet-5-5", price_input=3.0, price_output=15.0)
    s = compare_split.with_setting(base, "claude-haiku-5-5:high:768")
    assert (s.model, s.effort, s.image_px) == ("claude-haiku-5-5", "high", 768)
    assert s.prices == (0.10, 0.50)
    same = compare_split.with_setting(base, "")
    assert (same.model, same.effort, same.image_px) == (base.model, base.effort, base.image_px)
    assert compare_split.with_setting(base, "::768").image_px == 768


def test_setting_keeps_own_prices_for_the_configured_model() -> None:
    # A model without a list price (e.g. behind an OpenAI-compatible server) keeps PRICE_*_USD_PER_MTOK
    base = Settings(ai_provider="openai", model="local-model", price_input=0.0, price_output=0.0)
    for text in ("", ":low", "local-model:medium:768"):
        assert compare_split.with_setting(base, text).prices == (0.0, 0.0)
    assert compare_split.with_setting(base, "claude-haiku-5-5").prices == (0.10, 0.50)
    with pytest.raises(ValueError, match="No price is known"):
        compare_split.with_setting(base, "other-model")
