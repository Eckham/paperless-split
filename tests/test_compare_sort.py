from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

import pytest

from app.models import Batch, Page

# tools/ is not a package: the script is loaded by its path
_SPEC = importlib.util.spec_from_file_location(
    "compare_sort", Path(__file__).resolve().parent.parent / "tools" / "compare_sort.py"
)
compare_sort = importlib.util.module_from_spec(_SPEC)
sys.modules["compare_sort"] = compare_sort  # dataclass looks the module up there
_SPEC.loader.exec_module(compare_sort)

disturb, evaluate, documents = compare_sort.disturb, compare_sort.evaluate, compare_sort.documents


def test_documents_without_deleted_pages() -> None:
    pages = [
        Page(id=1, doc_start=True),
        Page(id=2, removed=True),
        Page(id=3),
        Page(id=4, doc_start=True, removed=True),
        Page(id=5, doc_start=True),
    ]
    batch = Batch(id="s", name="Test", mode="single", created=datetime.now().astimezone(), pages=pages)
    assert documents(batch) == [[1, 3], [5]]


def test_disturbance_pairs_only_swaps_the_pages_of_a_sheet() -> None:
    # Sheets: (1, 2), (3, 4), (5, 6). Page 4 is missing (blank back side): page 3 stays where it is
    assert disturb([1, 2, 3, 5, 6], "pairs") == ([2, 1, 3, 6, 5], {})
    assert disturb([1, 2, 3, 4], "correct") == ([1, 2, 3, 4], {})
    assert disturb([1, 2, 3], "upside_down") == ([1, 2, 3], {1: 180, 2: 180, 3: 180})
    assert disturb([1, 2, 3], "misfed") == ([2, 1, 3], {1: 180, 2: 180, 3: 180})
    assert disturb([1, 2, 3, 5], "backward") == ([5, 3, 2, 1], {})
    assert disturb([1, 2, 3], "flipped") == ([3, 2, 1], {1: 180, 2: 180, 3: 180})


def test_disturbance_scattered_is_repeatable() -> None:
    ids = list(range(1, 31))
    first, turn = disturb(ids, "scattered", seed=7)
    assert first == disturb(ids, "scattered", seed=7)[0] and turn == {}
    assert sorted(first) == ids and first != ids
    assert disturb([1, 2], "scattered") == ([1, 2], {})
    with pytest.raises(ValueError, match="Unknown disturbance"):
        disturb(ids, "landscape")


def test_evaluation_counts_contiguous_documents() -> None:
    wanted = [[1, 2], [3], [4, 5, 6]]
    disturbed = [2, 1, 3, 5, 4, 6]
    # The order of the documents among themselves does not count
    good = evaluate(wanted, disturbed, [4, 5, 6, 1, 2, 3], {})
    assert (good.documents, good.documents_correct, good.wrong) == (2, 2, [])
    assert good.disturbed == 2 and good.pages == 6

    # Document 1 is still the wrong way round, document 4 is torn apart
    bad = evaluate(wanted, disturbed, [2, 1, 4, 5, 3, 6], {1: 0, 2: 180, 3: 540})
    assert (bad.documents, bad.documents_correct) == (2, 0)
    assert bad.wrong == ["1 (2 S.)", "4 (3 S.)"]
    assert bad.rotation_wrong == [2, 3]
    assert bad.relocated == 2  # pages 4 and 5 have swapped places, page 3 moved in the process
