from __future__ import annotations

from datetime import datetime

import pytest
from PIL import Image, ImageDraw

from app.imaging.blank import dark_share, is_blank
from app.models import (
    AiHint,
    Batch,
    Page,
    PageInput,
    ReviewInput,
    apply_review,
    build_documents,
    group_pages,
    is_uncertain,
)

THRESHOLD = 0.005


def _page(content: bool = False) -> Image.Image:
    image = Image.new("RGB", (1000, 1400), (250, 250, 248))
    if content:
        pen = ImageDraw.Draw(image)
        for y in range(200, 1200, 40):
            pen.rectangle((120, y, 880, y + 8), fill=(20, 20, 20))
    return image


def test_white_page_is_blank() -> None:
    assert is_blank(dark_share(_page()), THRESHOLD)


def test_page_with_text_is_not_blank() -> None:
    assert not is_blank(dark_share(_page(content=True)), THRESHOLD)


def test_margin_and_dust_do_not_count() -> None:
    image = _page()
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 0, 30, 1400), fill="black")  # feeder shadow at the edge
    pen.ellipse((500, 700, 503, 703), fill="black")  # speck of dust
    assert is_blank(dark_share(image), THRESHOLD)


def test_print_showing_through_counts_as_blank() -> None:
    image = _page()
    pen = ImageDraw.Draw(image)
    for y in range(200, 1200, 40):
        pen.rectangle((120, y, 880, y + 8), fill=(205, 205, 205))
    assert is_blank(dark_share(image), THRESHOLD)


def test_one_line_of_text_is_not_blank() -> None:
    image = _page()
    ImageDraw.Draw(image).rectangle((120, 300, 880, 316), fill=(20, 20, 20))
    assert not is_blank(dark_share(image), THRESHOLD)


# --- Model ---


def _batch(pages: list[Page]) -> Batch:
    return Batch(id="0123456789ab", name="Test", mode="two_pass", created=datetime.now().astimezone(), pages=pages)


def test_grouping_first_page_always_starts() -> None:
    pages = [Page(id=1), Page(id=2), Page(id=3, doc_start=True), Page(id=4)]
    assert [[s.id for s in g] for g in group_pages(pages)] == [[1, 2], [3, 4]]


def test_documents_without_deleted_excluded_and_empty() -> None:
    pages = [
        Page(id=1, doc_start=True, title=" Rechnung "),
        Page(id=2, removed=True),
        Page(id=3, doc_start=True, excluded=True),
        Page(id=4, doc_start=True, removed=True),
        Page(id=5, doc_start=True, rotation=90),
        Page(id=6),
    ]
    documents = build_documents(pages)
    assert [(d.no, d.title, d.pages, d.rotations) for d in documents] == [
        (1, "Rechnung", [1], [0]),
        (2, "", [5, 6], [90, 0]),
    ]


def test_uncertain_only_until_confirmed() -> None:
    assert is_uncertain(Page(id=2, ai=AiHint(confidence="low", reason="x")))
    assert not is_uncertain(Page(id=2, ai=AiHint(confidence="high", reason="x")))
    assert not is_uncertain(Page(id=2, ai=AiHint(confidence="medium", reason="x", ok=True)))
    assert not is_uncertain(Page(id=2))


def test_apply_review() -> None:
    batch = _batch(
        [
            Page(id=1, doc_start=True, dark_ratio=0.1),
            Page(id=2, ai=AiHint(confidence="low", reason="unclear")),
            Page(id=3),
        ]
    )
    payload = ReviewInput(
        pages=[
            PageInput(id=2, title="Zweites zuerst", ai_ok=True),  # doc_start missing: the first page starts anyway
            PageInput(id=1, rotation=180, removed=True, removed_reason="manual", title="wird verworfen"),
            PageInput(id=3, doc_start=True, excluded=True, title="Drittes"),
        ]
    )
    apply_review(batch, payload)
    first, second, third = batch.pages
    assert (first.id, first.doc_start, first.title, first.ai.ok) == (2, True, "Zweites zuerst", True)
    assert (second.id, second.rotation, second.removed, second.removed_reason, second.title) == (
        1,
        180,
        True,
        "manual",
        "",
    )
    assert second.dark_ratio == 0.1
    assert (third.doc_start, third.excluded, third.title) == (True, True, "Drittes")


@pytest.mark.parametrize("ids", [[1, 2], [1, 2, 2], [1, 2, 4], [1, 2, 3, 4]])
def test_review_with_wrong_page_list(ids: list[int]) -> None:
    batch = _batch([Page(id=1, doc_start=True), Page(id=2), Page(id=3)])
    with pytest.raises(ValueError):
        apply_review(batch, ReviewInput(pages=[PageInput(id=i) for i in ids]))
