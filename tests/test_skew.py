"""Deskewing: measure the skew (without AI), straighten preview and PDF, can be switched off per page."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pikepdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import jobs
from app.config import Settings
from app.imaging import pdf_ops, skew
from app.main import create_app
from app.models import BatchStatus, Page, ReviewInput, apply_review, build_documents
from app.store import Store
from tests.test_api import HEADERS, FakeWorker
from tests.test_jobs import FakePaperless


def text_page(angle: float = 0.0, width: int = 1000, height: int = 1414) -> Image.Image:
    """A page with text lines (bars of varying length), skewed counter-clockwise by `angle` degrees."""
    image = Image.new("RGB", (width, height), "white")
    pen = ImageDraw.Draw(image)
    for i, y in enumerate(range(140, height - 160, 34)):
        if i % 7 == 6:
            continue  # paragraph
        pen.rectangle((110, y, width - 110 - (i * 53) % 260, y + 11), fill=(25, 25, 25))
    return image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor="white") if angle else image


def as_pdf(tmp_path: Path, image: Image.Image, name: str = "page", page_rotation: int = 0) -> Path:
    """PDF with the image as an unchanged embedded JPEG. With a page rotation the image lies rotated in the file
    and /Rotate sets it upright again: some devices deliver landscape format this way."""
    if page_rotation:
        image = image.rotate(page_rotation, expand=True)  # counter-clockwise, /Rotate rotates clockwise
    jpeg = tmp_path / f"{name}.jpg"
    image.save(jpeg, "JPEG", quality=92)
    raw = tmp_path / f"{name}-roh.pdf"
    pdf_ops.pdf_from_jpegs([jpeg], 120, raw)
    if not page_rotation:
        return raw
    dest = tmp_path / f"{name}.pdf"
    with pikepdf.open(raw) as pdf:
        pdf.pages[0].obj.Rotate = page_rotation
        pdf.save(dest)
    return dest


def render_page(file: Path, page: int = 1) -> Image.Image:
    images: list[Image.Image] = []
    pdf_ops.render_pages(file, lambda _, image: images.append(image))
    return images[page - 1]


def content(page: pikepdf.Page) -> bytes:
    """The page content, whether it consists of one stream or several."""
    streams = page.obj.Contents
    return b"".join(s.read_bytes() for s in (streams if isinstance(streams, pikepdf.Array) else [streams]))


# --- Measuring ---------------------------------------------------------------


@pytest.mark.parametrize("skewed", [-4.5, -2.3, -0.8, 0.6, 1.2, 3.7])
def test_measurement_hits_known_skews(skewed: float) -> None:
    angle, gain = skew.measure(text_page(skewed))
    assert angle == pytest.approx(-skewed, abs=0.2)  # rotating back straightens the page
    assert gain >= skew.MIN_GAIN


def test_straight_and_blank_pages_stay() -> None:
    assert skew.correction(text_page(), 0.3, 5) == 0.0
    assert skew.correction(Image.new("RGB", (1000, 1414), "white"), 0.3, 5) == 0.0
    assert skew.measure(Image.new("RGB", (1000, 1414), "white")) == (0.0, 1.0)


def test_deskew_only_within_range() -> None:
    assert skew.correction(text_page(1.0), 0.3, 5) == pytest.approx(-1.0, abs=0.2)
    assert skew.correction(text_page(1.0), 1.5, 5) == 0.0  # below the minimum skew
    # Above the range: do not rotate "half" by 5°, but not at all
    assert skew.correction(text_page(6.0), 0.3, 5) == 0.0
    assert skew.measure(text_page(6.0))[0] == pytest.approx(-6.0, abs=0.2)


def test_page_without_lines_is_not_rotated() -> None:
    image = Image.new("RGB", (1000, 1414), "white")
    ImageDraw.Draw(image).ellipse((250, 450, 750, 950), fill=(40, 40, 40))  # a photo, a stamp: no lines
    assert skew.correction(image, 0.3, 5) == 0.0


# --- PDF ---------------------------------------------------------------------


@pytest.mark.parametrize("page_rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("user_rotation", [0, 90])
def test_document_is_straight_like_the_preview(tmp_path: Path, page_rotation: int, user_rotation: int) -> None:
    source = as_pdf(tmp_path, text_page(1.6), page_rotation=page_rotation)
    preview = render_page(source)  # this is how the user sees the page: upright but skewed
    angle = skew.correction(preview, 0.3, 5)
    assert angle == pytest.approx(-1.6, abs=0.2)

    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, user_rotation, None, angle)], dest)
    result = render_page(dest)
    if user_rotation:
        result = result.rotate(user_rotation, expand=True)  # set upright again for measuring
    assert abs(skew.measure(result)[0]) <= 0.2
    # The deskewed preview shows the same image
    assert abs(skew.measure(pdf_ops.rotate_preview(preview, angle))[0]) <= 0.2
    assert result.size == preview.size


def test_deskew_leaves_image_data_and_page_size_unchanged(tmp_path: Path) -> None:
    single_pdf = as_pdf(tmp_path, text_page(1.2))
    source = tmp_path / "zwei.pdf"
    pdf_ops.concatenate([single_pdf, single_pdf], source)
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, None, -1.2), (2, 0, None, 0.0)], dest)
    with pikepdf.open(source) as original, pikepdf.open(dest) as pdf:
        raw = original.pages[0].Resources.XObject.Im0.read_raw_bytes()
        assert all(page.Resources.XObject.Im0.read_raw_bytes() == raw for page in pdf.pages)
        assert [float(w) for w in pdf.pages[0].mediabox] == [float(w) for w in original.pages[0].mediabox]
        rotated, untouched = (content(page) for page in pdf.pages)
        assert rotated.startswith(b"q ") and b" cm" in rotated and rotated.rstrip().endswith(b"Q")
        assert b" cm\n" not in untouched[:60]  # without an angle the content stays as it was
    assert abs(skew.measure(render_page(dest, 1))[0]) <= 0.2
    assert skew.measure(render_page(dest, 2))[0] == pytest.approx(-1.2, abs=0.2)


def test_crop_refers_to_the_deskewed_page(tmp_path: Path) -> None:
    source = as_pdf(tmp_path, text_page(2.0))
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, [0.1, 0.1, 0.9, 0.5], -2.0)], dest)
    result = render_page(dest)
    expected = pdf_ops.rotate_preview(render_page(source), -2.0)
    b, h = expected.size
    cutout = expected.crop((int(b * 0.1), int(h * 0.1), int(b * 0.9), int(h * 0.5)))
    assert result.width / result.height == pytest.approx(cutout.width / cutout.height, rel=0.02)
    assert abs(skew.measure(result.resize(cutout.size))[0]) <= 0.3


# --- Preparation -------------------------------------------------------------


def batch_with(store: Store, tmp_path: Path, images: list[Image.Image]):
    batch = store.create("Ordner Test", "single", True)
    input_dir = store.input_dir(batch.id)
    input_dir.mkdir()
    parts = [as_pdf(tmp_path, image, f"s{i}") for i, image in enumerate(images)]
    pdf_ops.concatenate(parts, input_dir / "000.pdf")
    return batch


def test_preparation_measures_and_stores_both_previews(store: Store, settings: Settings, tmp_path: Path) -> None:
    empty = Image.new("RGB", (1000, 1414), "white")
    batch = batch_with(store, tmp_path, [text_page(1.4), text_page(), empty])
    jobs.prepare(store, settings, batch.id)
    skewed, deskew, blank_one = store.load(batch.id).pages

    assert skewed.skew == pytest.approx(-1.4, abs=0.2) and skewed.deskew and skewed.deskew_angle() == skewed.skew
    assert (deskew.skew, blank_one.skew, blank_one.removed) == (0.0, 0.0, True)
    # Preview deskewed, next to it the page as it came from the scanner
    with Image.open(store.image(batch.id, 1, "large")) as image:
        assert abs(skew.measure(image)[0]) <= 0.2
    with Image.open(store.image(batch.id, 1, "large_raw")) as image:
        assert skew.measure(image)[0] == pytest.approx(-1.4, abs=0.2)
    assert store.image(batch.id, 1, "thumb_raw").is_file()
    assert not store.image(batch.id, 2, "large_raw").exists() and not store.image(batch.id, 3, "large_raw").exists()


def test_preparation_without_deskew(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = batch_with(store, tmp_path, [text_page(1.4)])
    jobs.prepare(store, replace(settings, deskew=False), batch.id)
    assert store.load(batch.id).pages[0].skew == 0.0
    assert not store.image(batch.id, 1, "large_raw").exists()
    with Image.open(store.image(batch.id, 1, "large")) as image:
        assert skew.measure(image)[0] == pytest.approx(-1.4, abs=0.2)


def test_settings() -> None:
    s = Settings.from_env({})
    assert (s.deskew, s.deskew_min, s.deskew_max) == (True, 0.3, 5.0)
    s = Settings.from_env({"DESKEW": "false", "DESKEW_MIN_DEG": "0.5", "DESKEW_MAX_DEG": "3"})
    assert (s.deskew, s.deskew_min, s.deskew_max) == (False, 0.5, 3.0)
    with pytest.raises(ValueError, match="DESKEW"):
        Settings.from_env({"DESKEW_MIN_DEG": "4", "DESKEW_MAX_DEG": "3"})


# --- Review state and import -------------------------------------------------


def test_documents_carry_the_deskew() -> None:
    pages = [Page(id=1, doc_start=True, skew=0.9), Page(id=2, skew=-1.1, deskew=False), Page(id=3)]
    assert build_documents(pages)[0].deskews == [0.9, 0.0, 0.0]


def test_review_switches_deskew_per_page(store: Store) -> None:
    batch = store.create("Test", "single", True)
    batch.pages = [Page(id=1, doc_start=True, skew=0.9), Page(id=2, skew=-1.1)]
    payload = ReviewInput.model_validate({"pages": [{"id": 1, "doc_start": True, "deskew": False}, {"id": 2}]})
    apply_review(batch, payload)
    # The measured angle stays even if the interface does not send it along
    assert [(s.skew, s.deskew, s.deskew_angle()) for s in batch.pages] == [(0.9, False, 0.0), (-1.1, True, -1.1)]


def test_import_deskews_the_pdf(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = batch_with(store, tmp_path, [text_page(1.4), text_page(1.4)])
    jobs.prepare(store, settings, batch.id)
    with store.edit(batch.id) as s:
        s.pages[1].deskew = False  # the user wants the second page as it is
        s.documents = build_documents(s.pages)
        s.status = BatchStatus.IMPORTING
    jobs.import_batch(store, settings, batch.id, FakePaperless(), wait_for=lambda _: None)
    file = store.document(batch.id, 1)
    assert abs(skew.measure(render_page(file, 1))[0]) <= 0.2
    assert skew.measure(render_page(file, 2))[0] == pytest.approx(-1.4, abs=0.2)


def test_images_and_settings_in_the_api(settings: Settings, tmp_path: Path) -> None:
    settings = replace(settings, paperless_api_token="", anthropic_api_key="")
    store = Store(settings.data_dir)
    batch = batch_with(store, tmp_path, [text_page(1.4), text_page()])
    jobs.prepare(store, settings, batch.id)
    with store.edit(batch.id) as s:
        s.status = BatchStatus.REVIEW
    with TestClient(create_app(settings, FakeWorker())) as client:
        base = f"/api/batches/{batch.id}"
        assert client.get(f"{base}/pages/1/large_raw").status_code == 200
        assert client.get(f"{base}/pages/1/thumb_raw").status_code == 200
        assert client.get(f"{base}/pages/2/large_raw").status_code == 404  # the page was not skewed
        assert client.get(f"{base}/pages/1/irgendwas").status_code == 404
        assert client.get(f"{base}/pages/1/content?raw=true").status_code == 200

        pages = client.get(base).json()["pages"]
        assert pages[0]["skew"] == pytest.approx(-1.4, abs=0.2) and pages[0]["deskew"] is True
        payload = [{"id": s["id"], "doc_start": s["doc_start"], "deskew": s["id"] != 1} for s in pages]
        assert client.put(f"{base}/review", headers=HEADERS, json={"pages": payload}).status_code == 200
        saved = store.load(batch.id).pages[0]
        assert (saved.deskew, saved.skew) == (False, pages[0]["skew"])

        assert client.post(f"{base}/import", headers=HEADERS, json={"tag_mode": "none"}).status_code == 202
        assert store.load(batch.id).documents[0].deskews == [0.0, 0.0]

        assert client.get("/api/config").json()["deskew"] is True
        status = client.get("/api/status").json()
        assert (status["deskew"], status["deskew_min"], status["deskew_max"]) == (True, 0.3, 5.0)
