"""Contrast: measure faint print (without AI), raise it in the AI image and the PDF, selectable per page."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

import pikepdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pydantic import ValidationError

from app import jobs
from app.config import Settings
from app.imaging import contrast, pdf_ops
from app.imaging.blank import dark_share
from app.main import create_app
from app.models import BatchStatus, Faint, Page, ReviewInput, apply_review, build_documents
from app.store import Store
from tests.conftest import make_pdf
from tests.test_api import HEADERS, FakeWorker
from tests.test_jobs import FakePaperless
from tests.test_skew import as_pdf, batch_with, render_page, text_page

YELLOW = (252, 242, 212)
# Spots of the drawn page as fractions: in the middle of the first bar and in the paper above it
IN_PRINT = (0.5, 145 / 1414)
IN_PAPER = (0.5, 70 / 1414)


def faint_page(paper: tuple[int, int, int] = YELLOW, ink: int = 168, gray: bool = False) -> Image.Image:
    """A page with text lines like text_page(), but in faint grey on coloured paper."""
    image = Image.new("RGB", (1000, 1414), paper)
    pen = ImageDraw.Draw(image)
    for i, y in enumerate(range(140, 1414 - 160, 34)):
        if i % 7 != 6:
            pen.rectangle((110, y, 890 - (i * 53) % 260, y + 11), fill=(ink, ink, ink))
    return image.convert("L") if gray else image


def sample_at(image: Image.Image, spot: tuple[float, float]) -> tuple[int, ...]:
    color = image.convert("RGB").getpixel((round(image.width * spot[0]), round(image.height * spot[1])))
    return tuple(color)


def image_data(page: pikepdf.Page) -> pikepdf.Object:
    return next(iter(page.Resources.XObject.values()))


# --- Measuring ---------------------------------------------------------------


def test_faint_page_is_measured() -> None:
    measurement = contrast.measure(faint_page())
    assert measurement is not None
    assert measurement.black == 168
    assert measurement.paper == list(YELLOW) and measurement.white == list(YELLOW)  # even paper
    assert contrast.gain(measurement.black, measurement.paper) == pytest.approx(255 / (252 - 168))


def test_blotchy_paper_gets_a_lower_white_point() -> None:
    image = faint_page()
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 1260, 1000, 1414), fill=(244, 230, 209))  # darker stripe, about a tenth of the page
    measurement = contrast.measure(image)
    assert measurement is not None
    assert measurement.paper == list(YELLOW) and measurement.white == [244, 230, 209]


def test_white_point_keeps_distance_from_black_point() -> None:
    image = faint_page()
    ImageDraw.Draw(image).rectangle((0, 1260, 1000, 1414), fill=(244, 230, 190))  # blue would be below the distance
    measurement = contrast.measure(image)
    assert measurement is not None and measurement.white == [244, 230, measurement.black + 40]


@pytest.mark.parametrize(
    "image",
    [
        text_page(),  # strong print
        Image.new("RGB", (1000, 1414), "white"),  # blank
        Image.new("RGB", (1000, 1414), (90, 90, 90)),  # dark page
        Image.linear_gradient("L").resize((1000, 1414)),  # photo: the middle of the histogram is not paper
    ],
    ids=["strong", "empty", "dark_ratio", "foto"],
)
def test_what_is_not_faint_stays(image: Image.Image) -> None:
    assert contrast.measure(image) is None


def test_almost_empty_page_with_black_print_is_not_faint() -> None:
    image = Image.new("RGB", (1000, 1414), "white")
    ImageDraw.Draw(image).rectangle((110, 140, 600, 151), fill=(20, 20, 20))
    # Computed over all pixels, the darkest half percent would be at white here: the print is what is measured
    assert contrast.measure(image) is None


def test_threshold_is_configurable() -> None:
    image = faint_page(ink=80)  # gain 255 / (252 - 80) = 1.48
    assert contrast.measure(image) is None
    assert contrast.measure(image, min_gain=1.4) is not None


# --- Calculating -------------------------------------------------------------


def test_levels_per_kind() -> None:
    faint = Faint(black=140, paper=[252, 242, 212], white=[238, 222, 183])
    assert contrast.levels(faint, "white") == [140.0, 238.0, 222.0, 183.0]
    assert contrast.levels(faint, "off") is None and contrast.levels(None, "white") is None
    color = contrast.levels(faint, "paper")
    # Paper colour stays: the paper maps onto itself, the black point onto black
    paper = contrast.apply(Image.new("RGB", (1, 1), (252, 242, 212)), color)
    black = contrast.apply(Image.new("RGB", (1, 1), (140, 140, 140)), color)
    assert paper.getpixel((0, 0)) == (252, 242, 212) and black.getpixel((0, 0)) == (0, 0, 0)


def test_apply_stretches_and_clamps() -> None:
    image = Image.new("RGB", (3, 1))
    image.putdata([(100, 100, 100), (150, 150, 150), (240, 230, 210)])
    new = contrast.apply(image, [100.0, 200.0, 200.0, 200.0])
    assert [new.getpixel((x, 0)) for x in range(3)] == [(0, 0, 0), (128, 128, 128), (255, 255, 255)]
    assert contrast.apply(image, None) is image


def test_decode_for_colour_and_grey() -> None:
    assert contrast.decode([100.0, 200.0, 200.0, 150.0], 3) == [-1.0, 1.55, -1.0, 1.55, -2.0, 3.1]
    assert contrast.decode([100.0, 200.0, 200.0, 200.0], 1) == [-1.0, 1.55]


# --- PDF ---------------------------------------------------------------------


def test_document_gets_decode_and_image_data_stays(tmp_path: Path) -> None:
    single_pdf = as_pdf(tmp_path, faint_page())
    source = tmp_path / "zwei.pdf"
    pdf_ops.concatenate([single_pdf, single_pdf], source)
    preview = render_page(source)
    stretch = contrast.levels(contrast.measure(preview), "white")
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, None, 0.0, stretch), (2, 0)], dest)

    with pikepdf.open(source) as original, pikepdf.open(dest) as pdf:
        raw = image_data(original.pages[0]).read_raw_bytes()
        enhanced, untouched = (image_data(page) for page in pdf.pages)
        assert enhanced.read_raw_bytes() == raw and untouched.read_raw_bytes() == raw
        assert [float(w) for w in enhanced.Decode] == contrast.decode(stretch, 3)
        assert "/Decode" not in untouched
        assert enhanced.Filter == pikepdf.Name.DCTDecode and int(enhanced.Width) == 1000

    # The rendered document shows what apply computes for the preview
    expected = contrast.apply(preview, stretch)
    result = render_page(dest, 1)
    for spot in (IN_PRINT, IN_PAPER):
        assert sample_at(result, spot) == pytest.approx(sample_at(expected, spot), abs=6)
    assert max(sample_at(result, IN_PRINT)) < 40 and min(sample_at(result, IN_PAPER)) > 245
    assert sample_at(render_page(dest, 2), IN_PRINT) == pytest.approx((168, 168, 168), abs=6)


def test_paper_colour_stays_in_the_document(tmp_path: Path) -> None:
    source = as_pdf(tmp_path, faint_page())
    stretch = contrast.levels(contrast.measure(render_page(source)), "paper")
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, None, 0.0, stretch)], dest)
    result = render_page(dest)
    assert sample_at(result, IN_PAPER) == pytest.approx(YELLOW, abs=5)
    assert max(sample_at(result, IN_PRINT)) < 40


def test_shared_image_stays_on_the_other_page(tmp_path: Path) -> None:
    single_pdf = as_pdf(tmp_path, faint_page())
    source = tmp_path / "geteilt.pdf"
    with pikepdf.open(single_pdf) as pdf:
        pdf.pages.append(pdf.pages[0])  # second page with the same image object
        pdf.save(source)
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, None, 0.0, [168.0, 252.0, 242.0, 212.0]), (2, 0)], dest)
    with pikepdf.open(dest) as pdf:
        assert "/Decode" in image_data(pdf.pages[0]) and "/Decode" not in image_data(pdf.pages[1])
    assert max(sample_at(render_page(dest, 1), IN_PRINT)) < 40
    assert sample_at(render_page(dest, 2), IN_PRINT) == pytest.approx((168, 168, 168), abs=6)


def test_greyscale_image_gets_a_white_point(tmp_path: Path) -> None:
    source = as_pdf(tmp_path, faint_page(paper=(240, 240, 240), gray=True))
    stretch = contrast.levels(contrast.measure(render_page(source)), "white")
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 0, None, 0.0, stretch)], dest)
    with pikepdf.open(dest) as pdf:
        assert len(image_data(pdf.pages[0]).Decode) == 2
    result = render_page(dest)
    assert max(sample_at(result, IN_PRINT)) < 40 and min(sample_at(result, IN_PAPER)) > 245


def test_crop_rotation_and_deskew_work_with_contrast(tmp_path: Path) -> None:
    source = as_pdf(tmp_path, faint_page())
    dest = tmp_path / "aus.pdf"
    pdf_ops.create_document(source, [(1, 90, [0.05, 0.05, 0.95, 0.5], 0.8, [168.0, 252.0, 242.0, 212.0])], dest)
    result = render_page(dest)
    assert result.height > result.width  # the upper half (landscape), rotated by 90°
    assert result.convert("L").getextrema()[0] < 40  # the print has become dark


def test_only_scanned_pages_can_be_enhanced(tmp_path: Path) -> None:
    scan = as_pdf(tmp_path, faint_page())
    assert pdf_ops.contrast_pages(scan) == {1}
    # Small images on a large page (logo on a text page): the PDF could only raise the image
    assert pdf_ops.contrast_pages(make_pdf(tmp_path / "klein.pdf", [1, 2])) == set()
    already = tmp_path / "schon.pdf"
    with pikepdf.open(scan) as pdf:
        image_data(pdf.pages[0]).Decode = pikepdf.Array([1, 0, 1, 0, 1, 0])  # image with its own mapping
        pdf.save(already)
    assert pdf_ops.contrast_pages(already) == set()


def test_ai_image_with_raised_contrast(tmp_path: Path) -> None:
    large = tmp_path / "gross.jpg"
    faint_page().save(large, "JPEG", quality=92)
    stretch = [168.0, 252.0, 242.0, 212.0]
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 500))) as image:
        assert sample_at(image, IN_PRINT) == pytest.approx((168, 168, 168), abs=12)
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 500, stretch=stretch))) as image:
        assert max(sample_at(image, IN_PRINT)) < 50 and min(sample_at(image, IN_PAPER)) > 240


# --- Preparation -------------------------------------------------------------


def dust_page() -> Image.Image:
    """Blank page with a faint blotch: there is something to measure, but it is not printed all the same."""
    image = Image.new("RGB", (1000, 1414), "white")
    ImageDraw.Draw(image).rectangle((300, 600, 345, 640), fill=(170, 170, 170))
    return image


def test_preparation_detects_faint_pages_and_does_not_take_them_for_blank(
    store: Store, settings: Settings, tmp_path: Path
) -> None:
    faint = faint_page()
    assert dark_share(faint) < settings.blank_threshold  # this way the page would count as blank
    empty = Image.new("RGB", (1000, 1414), "white")
    batch = batch_with(store, tmp_path, [faint, text_page(), empty, dust_page()])
    jobs.prepare(store, settings, batch.id)
    first, strong, blank_one, dust = store.load(batch.id).pages

    assert first.faint is not None and not first.removed and first.contrast == "white"
    assert first.faint.black == pytest.approx(168, abs=4)
    assert first.faint.paper == pytest.approx(list(YELLOW), abs=3)
    assert first.dark_ratio > settings.blank_threshold and first.stretch() is not None
    assert strong.faint is None and not strong.removed and strong.stretch() is None
    assert (blank_one.faint, blank_one.removed, dust.faint, dust.removed) == (None, True, None, True)
    # The stored preview image stays as the page came from the scanner
    with Image.open(store.image(batch.id, 1, "large")) as image:
        assert sample_at(image, IN_PRINT) == pytest.approx((168, 168, 168), abs=8)


def test_skew_is_measured_on_the_enhanced_image(store: Store, settings: Settings, tmp_path: Path) -> None:
    skewed = faint_page().rotate(1.4, resample=Image.Resampling.BICUBIC, fillcolor=YELLOW)
    batch = batch_with(store, tmp_path, [skewed])
    jobs.prepare(store, settings, batch.id)
    page = store.load(batch.id).pages[0]
    assert page.faint is not None and page.skew == pytest.approx(-1.4, abs=0.2)


def test_preparation_without_contrast(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = batch_with(store, tmp_path, [faint_page()])
    jobs.prepare(store, replace(settings, contrast=False), batch.id)
    page = store.load(batch.id).pages[0]
    assert page.faint is None and page.removed  # as before the contrast enhancement


def test_settings() -> None:
    s = Settings.from_env({})
    assert (s.contrast, s.contrast_min) == (True, contrast.MIN_GAIN)
    s = Settings.from_env({"CONTRAST": "false", "CONTRAST_MIN_GAIN": "2"})
    assert (s.contrast, s.contrast_min) == (False, 2.0)
    with pytest.raises(ValueError, match="CONTRAST_MIN_GAIN"):
        Settings.from_env({"CONTRAST_MIN_GAIN": "1"})


# --- Review state and import -------------------------------------------------

FAINT = Faint(black=140, paper=[252, 242, 212], white=[238, 222, 183])


def test_documents_carry_the_contrast() -> None:
    pages = [
        Page(id=1, doc_start=True, faint=FAINT),
        Page(id=2, faint=FAINT, contrast="paper"),
        Page(id=3, faint=FAINT, contrast="off"),
        Page(id=4),
    ]
    white, color, excluded, regular = build_documents(pages)[0].contrasts
    assert white == [140.0, 238.0, 222.0, 183.0]
    assert color is not None and color[0] == 140.0 and color[1] > 252
    assert excluded is None and regular is None


def test_review_selects_contrast_per_page(store: Store) -> None:
    batch = store.create("Test", "single", True)
    batch.pages = [Page(id=1, doc_start=True, faint=FAINT), Page(id=2, faint=FAINT), Page(id=3)]
    payload = ReviewInput.model_validate(
        {"pages": [{"id": 1, "doc_start": True, "contrast": "paper"}, {"id": 2, "contrast": "off"}, {"id": 3}]}
    )
    apply_review(batch, payload)
    # The measurements stay even if the interface does not send them along
    assert [(s.faint, s.contrast) for s in batch.pages] == [(FAINT, "paper"), (FAINT, "off"), (None, "white")]
    with pytest.raises(ValidationError):
        ReviewInput.model_validate({"pages": [{"id": 1, "contrast": "bunt"}]})


def test_import_raises_contrast_in_the_pdf(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = batch_with(store, tmp_path, [faint_page(), faint_page(), faint_page()])
    jobs.prepare(store, settings, batch.id)
    with store.edit(batch.id) as s:
        s.pages[1].contrast = "paper"
        s.pages[2].contrast = "off"  # the user wants the third page as it is
        s.documents = build_documents(s.pages)
        s.status = BatchStatus.IMPORTING
    jobs.import_batch(store, settings, batch.id, FakePaperless(), wait_for=lambda _: None)
    file = store.document(batch.id, 1)
    white, color, excluded = (render_page(file, no) for no in (1, 2, 3))
    assert max(sample_at(white, IN_PRINT)) < 40 and min(sample_at(white, IN_PAPER)) > 245
    assert max(sample_at(color, IN_PRINT)) < 40 and sample_at(color, IN_PAPER) == pytest.approx(YELLOW, abs=6)
    assert sample_at(excluded, IN_PRINT) == pytest.approx((168, 168, 168), abs=6)


def test_older_documents_without_contrast_are_imported(store: Store, settings: Settings, tmp_path: Path) -> None:
    batch = batch_with(store, tmp_path, [faint_page()])
    jobs.prepare(store, settings, batch.id)
    with store.edit(batch.id) as s:
        s.documents = build_documents(s.pages)
        s.documents[0].contrasts = []  # state before the contrast enhancement
        s.status = BatchStatus.IMPORTING
    jobs.import_batch(store, settings, batch.id, FakePaperless(), wait_for=lambda _: None)
    assert sample_at(render_page(store.document(batch.id, 1)), IN_PRINT) == pytest.approx((168, 168, 168), abs=6)


def test_contrast_in_the_api(settings: Settings, tmp_path: Path) -> None:
    settings = replace(settings, paperless_api_token="", anthropic_api_key="")
    store = Store(settings.data_dir)
    batch = batch_with(store, tmp_path, [faint_page(), text_page()])
    jobs.prepare(store, settings, batch.id)
    with store.edit(batch.id) as s:
        s.status = BatchStatus.REVIEW
    with TestClient(create_app(settings, FakeWorker())) as client:
        base = f"/api/batches/{batch.id}"
        pages = client.get(base).json()["pages"]
        assert pages[0]["contrast"] == "white" and set(pages[0]["faint"]) == {"black", "paper", "white"}
        assert pages[1]["faint"] is None

        payload = [{"id": s["id"], "doc_start": s["doc_start"], "contrast": "paper"} for s in pages]
        assert client.put(f"{base}/review", headers=HEADERS, json={"pages": payload}).status_code == 200
        saved = store.load(batch.id).pages
        assert saved[0].contrast == "paper" and saved[0].faint is not None
        payload[0]["contrast"] = "bunt"
        assert client.put(f"{base}/review", headers=HEADERS, json={"pages": payload}).status_code == 422

        assert client.post(f"{base}/import", headers=HEADERS, json={"tag_mode": "none"}).status_code == 202
        first, second = store.load(batch.id).documents[0].contrasts
        assert first is not None and second is None  # the strongly printed page stays as it is

        assert client.get("/api/config").json()["contrast"] is True
        status = client.get("/api/status").json()
        assert (status["contrast"], status["contrast_min"]) == (True, contrast.MIN_GAIN)
