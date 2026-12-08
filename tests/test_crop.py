"""Cropping: validation of the values, conversion into the PDF for every page rotation, content detection."""

from __future__ import annotations

import io
from pathlib import Path

import pikepdf
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from app import jobs
from app.config import Settings
from app.imaging import pdf_ops
from app.imaging.blank import content_box, crop_image
from app.models import BatchStatus, Page, ReviewInput, build_documents, validate_crop
from app.store import Store
from tests.conftest import create_batch, weak_evidence
from tests.test_jobs import FakePaperless

RED, GREEN, BLUE, YELLOW = (220, 30, 30), (30, 160, 60), (40, 60, 220), (230, 210, 40)


def test_validate_values() -> None:
    assert validate_crop(None) is None
    assert validate_crop([0.1, 0.2, 0.61234567, 0.8]) == [0.1, 0.2, 0.6123, 0.8]
    assert validate_crop([0, 0, 1, 1]) is None and validate_crop([0.0005, 0, 0.9995, 1]) is None
    for wrong in ([0.5, 0.1, 0.4, 0.9], [0.1, 0.9, 0.5, 0.2], [-0.1, 0, 1, 1], [0, 0, 1, 1.01], [0.1, 0.1, 0.5]):
        with pytest.raises(ValueError):
            validate_crop(wrong)
    with pytest.raises(ValueError, match="zu klein"):
        validate_crop([0.1, 0.1, 0.14, 0.9])
    with pytest.raises(ValidationError):
        ReviewInput.model_validate({"pages": [{"id": 1, "crop": [0.6, 0.1, 0.5, 0.9]}]})


def four_fields(tmp_path: Path, turn: int = 0, cutout: list[float] | None = None) -> Path:
    """PDF with one page, 200 x 300 points: four coloured fields (top left red, top right green, bottom left
    blue, bottom right yellow). Optionally with a page rotation (/Rotate) and a CropBox in the file."""
    image = Image.new("RGB", (200, 300), "white")
    pen = ImageDraw.Draw(image)
    fields = (
        ((0, 0, 99, 149), RED),
        ((100, 0, 199, 149), GREEN),
        ((0, 150, 99, 299), BLUE),
        ((100, 150, 199, 299), YELLOW),
    )
    for box, color in fields:
        pen.rectangle(box, fill=color)
    jpeg = tmp_path / f"felder-{turn}.jpg"
    image.save(jpeg, "JPEG", quality=95, subsampling=0)
    raw = tmp_path / f"roh-{turn}.pdf"
    pdf_ops.pdf_from_jpegs([jpeg], 72, raw)
    dest = tmp_path / f"felder-{turn}-{bool(cutout)}.pdf"
    with pikepdf.open(raw) as pdf:
        if turn:
            pdf.pages[0].obj.Rotate = turn
        if cutout:
            pdf.pages[0].obj.CropBox = pikepdf.Array(cutout)
        pdf.save(dest)
    return dest


def render_page(file: Path) -> Image.Image:
    images: list[Image.Image] = []
    pdf_ops.render_pages(file, lambda _, image: images.append(image), long_edge=300)
    return images[0]


def color_at(image: Image.Image, x: float, y: float) -> str:
    """Name of the field colour at a spot (fractions of the image size)."""
    r, g, b = image.getpixel((int(x * (image.width - 1)), int(y * (image.height - 1))))
    names = {"red": RED, "green": GREEN, "blue": BLUE, "gelb": YELLOW}
    return min(names, key=lambda n: sum((a - c) ** 2 for a, c in zip((r, g, b), names[n], strict=True)))


@pytest.mark.parametrize("page_rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("user_rotation", [0, 90])
def test_crop_shows_what_the_preview_shows(tmp_path: Path, page_rotation: int, user_rotation: int) -> None:
    source = four_fields(tmp_path, page_rotation)
    preview = render_page(source)  # this is how the user sees the page before rotating it
    for crop, spot in (
        ([0.05, 0.05, 0.45, 0.45], (0.25, 0.25)),
        ([0.55, 0.55, 0.95, 0.95], (0.75, 0.75)),
        ([0.55, 0.05, 0.95, 0.45], (0.75, 0.25)),
    ):
        expected = color_at(preview, *spot)
        dest = tmp_path / "aus.pdf"
        pdf_ops.create_document(source, [(1, user_rotation, crop)], dest)
        result = render_page(dest)
        # The cutout contains only the one field, everywhere
        assert {color_at(result, x, y) for x in (0.1, 0.5, 0.9) for y in (0.1, 0.5, 0.9)} == {expected}
        # and has its shape: 40 % of the preview in each direction, tilted for a 90° user rotation
        width, height = (preview.width * 0.4, preview.height * 0.4)
        if user_rotation == 90:
            width, height = height, width
        assert result.width / result.height == pytest.approx(width / height, rel=0.03)


def test_crop_in_the_pdf_leaves_image_data_unchanged(tmp_path: Path) -> None:
    # Three identical pages as the source: every page of a batch occurs only once in a document
    single_pdf = four_fields(tmp_path)
    source = tmp_path / "drei.pdf"
    pdf_ops.concatenate([single_pdf, single_pdf, single_pdf], source)
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, [0.5, 0, 1, 0.5]), (2, 0), (3, 0, None)], dest)
    with pikepdf.open(source) as original, pikepdf.open(dest) as pdf:
        raw = original.pages[0].Resources.XObject.Im0.read_raw_bytes()
        assert all(page.Resources.XObject.Im0.read_raw_bytes() == raw for page in pdf.pages)
        # top right: x 100..200, y 150..300 (PDF counts from the bottom)
        assert [float(w) for w in pdf.pages[0].mediabox] == [100, 150, 200, 300]
        assert [float(w) for w in pdf.pages[0].cropbox] == [100, 150, 200, 300]
        assert [float(w) for w in pdf.pages[1].mediabox] == [0, 0, 200, 300]
        assert [float(w) for w in pdf.pages[2].mediabox] == [0, 0, 200, 300]
    # The source stays as it was
    with pikepdf.open(source) as original:
        assert [float(w) for w in original.pages[0].mediabox] == [0, 0, 200, 300]


def test_crop_within_an_existing_cropbox(tmp_path: Path) -> None:
    # The file already shows only the right half (green above yellow); the lower half of that is yellow
    source = four_fields(tmp_path, cutout=[100, 0, 200, 300])
    assert color_at(render_page(source), 0.5, 0.25) == "green"
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, [0.05, 0.55, 0.95, 0.95])], dest)
    result = render_page(dest)
    assert {color_at(result, x, y) for x in (0.1, 0.9) for y in (0.1, 0.9)} == {"gelb"}


def test_image_for_the_ai_is_cropped_and_rotated(tmp_path: Path) -> None:
    large = tmp_path / "gross.jpg"
    render_page(four_fields(tmp_path)).save(large, "JPEG", quality=95)
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 200, 0, [0.5, 0.5, 1, 1]))) as image:
        assert color_at(image, 0.5, 0.5) == "gelb" and image.width / image.height == pytest.approx(2 / 3, rel=0.03)
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 200, 90, [0.5, 0.5, 1, 1]))) as image:
        assert color_at(image, 0.5, 0.5) == "gelb" and image.width / image.height == pytest.approx(3 / 2, rel=0.03)
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 200))) as image:
        assert color_at(image, 0.25, 0.25) == "red"


def test_detect_content() -> None:
    with Image.open(io.BytesIO(weak_evidence())) as evidence:
        left, top, right, bottom = content_box(evidence)
    # The field is at 10–18 % of the width and 9–12.5 % of the height; the frame encloses it with some padding
    assert 0.06 < left < 0.1 and 0.05 < top < 0.09 and 0.18 < right < 0.22 and 0.125 < bottom < 0.17

    white = Image.new("RGB", (400, 566), "white")
    assert content_box(white) is None
    dusty = white.copy()
    dusty.putpixel((300, 400), (0, 0, 0))  # a single pixel is dust, not content
    assert content_box(dusty) is None
    full = white.copy()
    ImageDraw.Draw(full).rectangle((10, 10, 390, 556), fill="black")
    assert content_box(full) is None  # nothing to cut off
    edge = white.copy()
    ImageDraw.Draw(edge).rectangle((0, 0, 2, 565), fill=(90, 90, 90))  # shadow of the glass edge
    assert content_box(edge) is None

    assert crop_image(white, [0.25, 0.5, 0.75, 1]).size == (200, 283)
    assert crop_image(white, None) is white


def test_documents_carry_the_crops() -> None:
    pages = [
        Page(id=1, doc_start=True, crop=[0.1, 0.1, 0.5, 0.5]),
        Page(id=2, removed=True, crop=[0, 0, 0.5, 1]),
        Page(id=3),
    ]
    document = build_documents(pages)[0]
    assert (document.pages, document.crops) == ([1, 3], [[0.1, 0.1, 0.5, 0.5], None])


def test_import_crops_the_pdf(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = create_batch(store, tmp_path, [1, 3], [4, 2])
    jobs.prepare(store, settings, batch.id)
    with store.edit(batch.id) as s:
        s.pages[0].crop = [0, 0, 0.5, 0.5]
        for page in s.pages:
            page.removed = False
        s.documents = build_documents(s.pages)
        s.status = BatchStatus.IMPORTING
    jobs.import_batch(store, settings, batch.id, FakePaperless(), wait_for=lambda _: None)
    with pikepdf.open(store.merged(batch.id)) as original, pikepdf.open(store.document(batch.id, 1)) as pdf:
        whole = [float(w) for w in original.pages[0].mediabox]
        half = [float(w) for w in pdf.pages[0].mediabox]
        assert half[2] - half[0] == pytest.approx((whole[2] - whole[0]) / 2, abs=0.01)
        assert half[3] - half[1] == pytest.approx((whole[3] - whole[1]) / 2, abs=0.01)
        assert half[3] == pytest.approx(whole[3])  # the upper half
        assert [float(w) for w in pdf.pages[1].mediabox] == [float(w) for w in original.pages[1].mediabox]
