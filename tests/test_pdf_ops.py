from __future__ import annotations

import io
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from app.imaging import pdf_ops
from tests.conftest import idents, make_pdf


def test_page_count(tmp_path: Path) -> None:
    assert pdf_ops.page_count(make_pdf(tmp_path / "a.pdf", [1, 2, 3])) == 3


def test_page_count_rejects_foreign_files(tmp_path: Path) -> None:
    file = tmp_path / "bild.pdf"
    file.write_bytes(b"GIF89a kein PDF")
    with pytest.raises(pdf_ops.PdfInputError, match="keine PDF-Datei"):
        pdf_ops.page_count(file)


def test_page_count_rejects_broken_pdf(tmp_path: Path) -> None:
    file = tmp_path / "kaputt.pdf"
    file.write_bytes(b"%PDF-1.7\nnur der Kopf, sonst nichts")
    with pytest.raises(pdf_ops.PdfInputError):
        pdf_ops.page_count(file)


def test_merge_with_reversed_back_sides(tmp_path: Path) -> None:
    # Sheets 1-3: front sides 1, 3, 5; back sides 2, 4, 6. After turning over, the back side of sheet 3 comes first.
    front = make_pdf(tmp_path / "v.pdf", [1, 3, 5])
    back = make_pdf(tmp_path / "h.pdf", [6, 4, 2])
    dest = tmp_path / "m.pdf"
    assert pdf_ops.merge(front, back, dest, back_reversed=True) == 6
    assert idents(dest) == [1, 2, 3, 4, 5, 6]


def test_merge_without_reversal(tmp_path: Path) -> None:
    front = make_pdf(tmp_path / "v.pdf", [1, 3])
    back = make_pdf(tmp_path / "h.pdf", [2, 4])
    dest = tmp_path / "m.pdf"
    pdf_ops.merge(front, back, dest, back_reversed=False)
    assert idents(dest) == [1, 2, 3, 4]


def test_merge_reports_unequal_page_count(tmp_path: Path) -> None:
    front = make_pdf(tmp_path / "v.pdf", [1, 3, 5])
    back = make_pdf(tmp_path / "h.pdf", [4, 2])
    with pytest.raises(pdf_ops.PageCountError) as error:
        pdf_ops.merge(front, back, tmp_path / "m.pdf")
    assert (error.value.front, error.value.back) == (3, 2)
    assert "Vorderseiten: 3 Seiten, Rückseiten: 2 Seiten" in str(error.value)


def test_concatenate(tmp_path: Path) -> None:
    a = make_pdf(tmp_path / "a.pdf", [1, 2])
    b = make_pdf(tmp_path / "b.pdf", [3])
    dest = tmp_path / "m.pdf"
    assert pdf_ops.concatenate([a, b], dest) == 3
    assert idents(dest) == [1, 2, 3]


def test_create_document_with_order_and_rotation(tmp_path: Path) -> None:
    source = make_pdf(tmp_path / "m.pdf", [1, 2, 3, 4])
    dest = tmp_path / "documents" / "001.pdf"
    pdf_ops.create_document(source, [(3, 0), (2, 90), (4, 270)], dest)
    assert idents(dest) == [3, 2, 4]
    with pikepdf.open(dest) as pdf:
        assert [int(page.get("/Rotate", 0)) for page in pdf.pages] == [0, 90, 270]
    # The source stays unchanged
    assert idents(source) == [1, 2, 3, 4]


def test_document_aborts_while_writing_without_half_a_file(tmp_path: Path, monkeypatch) -> None:
    # The import does not recreate an existing file: only finished files may exist under the final name
    source = make_pdf(tmp_path / "m.pdf", [1, 2])
    dest = tmp_path / "documents" / "001.pdf"

    def aborts(pdf, file, *args, **kwargs):
        Path(file).write_bytes(b"%PDF-1.7 halb")
        raise OSError("No space left on device")

    monkeypatch.setattr(pikepdf.Pdf, "save", aborts)
    with pytest.raises(OSError):
        pdf_ops.create_document(source, [(1, 0)], dest)
    assert list(dest.parent.iterdir()) == []


def test_document_without_pages_is_an_error(tmp_path: Path) -> None:
    source = make_pdf(tmp_path / "m.pdf", [1])
    with pytest.raises(ValueError):
        pdf_ops.create_document(source, [], tmp_path / "x.pdf")


def test_render_and_preview(tmp_path: Path) -> None:
    source = make_pdf(tmp_path / "m.pdf", [1, 2])
    seen: list[int] = []

    def per_page(number: int, image: Image.Image) -> None:
        seen.append(number)
        assert max(image.size) == pytest.approx(pdf_ops.LARGE_PX, abs=2)
        pdf_ops.save_preview(image, tmp_path / "large" / f"{number}.jpg", tmp_path / "thumb" / f"{number}.jpg")

    assert pdf_ops.render_pages(source, per_page) == 2
    assert seen == [1, 2]
    with Image.open(tmp_path / "thumb" / "1.jpg") as thumb:
        assert max(thumb.size) <= pdf_ops.THUMB_PX


def test_ai_image_is_downscaled_and_rotated(tmp_path: Path) -> None:
    large = tmp_path / "g.jpg"
    Image.new("RGB", (700, 1400), "white").save(large, "JPEG")
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 1000))) as image:
        assert image.size == (500, 1000)
    with Image.open(io.BytesIO(pdf_ops.ai_image(large, 1000, turn=90))) as image:
        assert image.size == (1000, 500)
