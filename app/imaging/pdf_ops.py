"""PDF processing: validate, interleave front and back sides, preview images, create single documents.

Pages are always copied losslessly (pikepdf), never re-encoded. Rendering happens only for the preview (pypdfium2).
pdfium is not thread-safe: render_pages() may only run in one thread at a time (see app/jobs/worker.py).
"""

from __future__ import annotations

import io
import math
import os
from collections.abc import Callable, Sequence
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
from PIL import Image

from ..messages import M
from . import contrast
from .blank import crop_image

THUMB_PX = 320
LARGE_PX = 1400
# Contrast can only be raised on images. A page counts as a scan if its images together have at least as many
# pixels as the page area at this resolution (a logo on a text page is not enough).
_SCAN_FROM_DPI = 100


class PdfInputError(ValueError):
    """An uploaded file is not a usable PDF. The message is meant for the user."""


class PageCountError(PdfInputError):
    """Front and back sides of a bundle have different page counts."""

    def __init__(self, front: int, back: int) -> None:
        self.front = front
        self.back = back
        super().__init__(M("pdf.page_count", front=front, back=back))


def page_count(file: Path) -> int:
    """Page count of a PDF. Raises PdfInputError if the file is not a readable PDF."""
    with open(file, "rb") as f:
        if b"%PDF-" not in f.read(1024):
            raise PdfInputError(M("pdf.not_a_pdf", file=M("pdf.file_name", name=file.name)))
    try:
        with pikepdf.open(file) as pdf:
            count = len(pdf.pages)
    except pikepdf.PasswordError as error:
        raise PdfInputError(M("pdf.password", file=M("pdf.file_name", name=file.name))) from error
    except pikepdf.PdfError as error:
        raise PdfInputError(M("pdf.unreadable", file=M("pdf.file_name", name=file.name))) from error
    if count == 0:
        raise PdfInputError(M("pdf.empty", file=M("pdf.file_name", name=file.name)))
    return count


def merge(front: Path, back: Path, dest: Path, back_reversed: bool = True) -> int:
    """Interleaves front and back sides into F1, B1, F2, B2, and so on.

    back_reversed=True is the normal case for a feeder without duplex: after the first pass the stack was turned
    over as a whole, so the back side of the last sheet comes first.
    """
    with pikepdf.open(front) as v, pikepdf.open(back) as h:
        n = len(v.pages)
        if n != len(h.pages):
            raise PageCountError(n, len(h.pages))
        with pikepdf.new() as new:
            for i in range(n):
                new.pages.append(v.pages[i])
                new.pages.append(h.pages[n - 1 - i] if back_reversed else h.pages[i])
            new.save(dest)
    return 2 * n


def concatenate(files: Sequence[Path], dest: Path) -> int:
    """Concatenates several PDFs in the given order."""
    with pikepdf.new() as new:
        for file in files:
            with pikepdf.open(file) as pdf:
                new.pages.extend(pdf.pages)
        new.save(dest)
        return len(new.pages)


_COLOR_SPACE = {"L": "/DeviceGray", "RGB": "/DeviceRGB"}


def pdf_from_jpegs(files: Sequence[Path], dpi: int, dest: Path) -> int:
    """Writes a PDF with one page per JPEG file.

    The image data is embedded unchanged (DCTDecode), i.e. not re-encoded. The page size follows from pixel
    dimensions and resolution.
    """
    if not files:
        raise PdfInputError(M("pdf.no_scans"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with pikepdf.new() as pdf:
        for file in files:
            data = file.read_bytes()
            try:
                with Image.open(io.BytesIO(data)) as image:
                    if image.format != "JPEG":
                        raise PdfInputError(M("pdf.not_a_jpeg", file=file.name))
                    width, height, mode = image.width, image.height, image.mode
            except OSError as error:
                raise PdfInputError(M("pdf.scan_unreadable", file=file.name)) from error
            if mode not in _COLOR_SPACE:
                raise PdfInputError(M("pdf.color_space", file=file.name, mode=mode))
            width_pt, height_pt = width * 72.0 / dpi, height * 72.0 / dpi
            xobject = pikepdf.Stream(
                pdf,
                data,
                Type=pikepdf.Name.XObject,
                Subtype=pikepdf.Name.Image,
                Width=width,
                Height=height,
                ColorSpace=pikepdf.Name(_COLOR_SPACE[mode]),
                BitsPerComponent=8,
                Filter=pikepdf.Name.DCTDecode,
            )
            page = pdf.add_blank_page(page_size=(width_pt, height_pt))
            page.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=xobject))
            page.obj.Contents = pikepdf.Stream(pdf, f"q {width_pt:.3f} 0 0 {height_pt:.3f} 0 0 cm /Im0 Do Q".encode())
        pdf.save(dest)
        return len(pdf.pages)


def render_pages(
    file: Path,
    per_page: Callable[[int, Image.Image], None],
    long_edge: int = LARGE_PX,
) -> int:
    """Renders every page (long edge in pixels) and passes it to per_page(page_number, image). Numbers from 1."""
    pdf = pdfium.PdfDocument(str(file))
    try:
        count = len(pdf)
        for i in range(count):
            page = pdf[i]
            try:
                width, height = page.get_size()
                bitmap = page.render(scale=long_edge / max(width, height, 1.0))
                image = bitmap.to_pil().convert("RGB")
                bitmap.close()
            finally:
                page.close()
            per_page(i + 1, image)
        return count
    finally:
        pdf.close()


def save_preview(image: Image.Image, large: Path, thumb: Path) -> None:
    """Stores the large view and the thumbnail as JPEG."""
    large.parent.mkdir(parents=True, exist_ok=True)
    thumb.parent.mkdir(parents=True, exist_ok=True)
    image.save(large, "JPEG", quality=80, optimize=True)
    small = image.copy()
    small.thumbnail((THUMB_PX, THUMB_PX), Image.Resampling.LANCZOS)
    small.save(thumb, "JPEG", quality=72, optimize=True)


def rotate_preview(image: Image.Image, angle: float) -> Image.Image:
    """The preview image of a deskewed page.

    Rotated counter-clockwise by `angle` degrees around the page centre, same size, corners white. Matches
    what create_document does in the PDF.
    """
    return image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor="white")


def ai_image(
    large: Path,
    long_edge: int,
    turn: int = 0,
    crop: Sequence[float] | None = None,
    stretch: Sequence[float] | None = None,
) -> bytes:
    """Downscaled JPEG for the AI analysis.

    Cropped and rotated as the user has set it, and with raised contrast if the page is faint (stretch, see
    contrast.levels).
    """
    with Image.open(large) as image:
        image = crop_image(contrast.apply(image.convert("RGB"), stretch), list(crop) if crop else None)
        if turn % 360:
            image = image.rotate(-turn, expand=True)  # PIL rotates counter-clockwise
        image.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=75, optimize=True)
        return buffer.getvalue()


def _inherited(page: pikepdf.Page, name: str):
    """Value of a page attribute that may also be inherited from the parent nodes (MediaBox, CropBox, Rotate)."""
    node = page.obj
    for _ in range(50):  # guard against broken files with cycles
        if name in node:
            return node[name]
        if "/Parent" not in node:
            return None
        node = node["/Parent"]
    return None


def visible_area(page: pikepdf.Page) -> tuple[float, float, float, float, int]:
    """(x0, y0, x1, y1, rotation) of the area a viewer shows: the CropBox within the MediaBox."""
    media = [float(w) for w in (_inherited(page, "/MediaBox") or [0, 0, 595, 842])]
    cbox = [float(w) for w in (_inherited(page, "/CropBox") or media)]
    x0, x1 = max(min(media[0], media[2]), min(cbox[0], cbox[2])), min(max(media[0], media[2]), max(cbox[0], cbox[2]))
    y0, y1 = max(min(media[1], media[3]), min(cbox[1], cbox[3])), min(max(media[1], media[3]), max(cbox[1], cbox[3]))
    turn = int(_inherited(page, "/Rotate") or 0) % 360
    return x0, y0, x1, y1, turn


def crop_box(page_range: tuple[float, float, float, float, int], crop: Sequence[float]) -> list[float]:
    """Converts a crop of the preview image into PDF coordinates.

    The preview image shows the visible area in the rotation of the page (/Rotate, clockwise). The crop is
    given in fractions of that image, origin top left; PDF coordinates start at the bottom left and do not
    know the rotation.
    """
    x0, y0, x1, y1, turn = page_range
    width, height = x1 - x0, y1 - y0
    left, top, right, bottom = crop
    if turn == 90:  # left image edge = bottom edge of the page, top image edge = left edge
        return [x0 + top * width, y0 + left * height, x0 + bottom * width, y0 + right * height]
    if turn == 180:
        return [x1 - right * width, y0 + top * height, x1 - left * width, y0 + bottom * height]
    if turn == 270:  # left image edge = top edge of the page, top image edge = right edge
        return [x1 - bottom * width, y1 - right * height, x1 - top * width, y1 - left * height]
    return [x0 + left * width, y1 - bottom * height, x0 + right * width, y1 - top * height]


def straighten(page: pikepdf.Page, angle: float) -> None:
    """Rotates the content of a page counter-clockwise by `angle` degrees around the centre of the visible area.

    For this the page content is wrapped in a rotation matrix (q … cm … Q). The image data stays unchanged,
    the page keeps its size; whatever rotates beyond the edge is lost, the corners stay empty. A small
    rotation looks the same with and without the page's /Rotate, so the page rotation does not matter here.
    """
    x0, y0, x1, y1, _ = visible_area(page)
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    angle_rad = math.radians(angle)
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    matrix = f"q {c:.6f} {s:.6f} {-s:.6f} {c:.6f} {mx - mx * c + my * s:.4f} {my - mx * s - my * c:.4f} cm\n"
    page.contents_add(matrix.encode("ascii"), prepend=True)
    page.contents_add(b"\nQ\n", prepend=False)


_COLOR_CHANNELS = {"/DeviceRGB": 3, "/CalRGB": 3, "/DeviceGray": 1, "/CalGray": 1}


def _channels(image: pikepdf.Object) -> int:
    """Number of colour channels of an image whose contrast can be raised via /Decode, otherwise 0.

    These are images with 8 bits per channel in grey or RGB. Masks, images with a colour table, CMYK and images
    that already have a /Decode array stay as they are.
    """
    if not isinstance(image, pikepdf.Stream) or image.get("/Subtype") != pikepdf.Name.Image:
        return 0
    if image.get("/ImageMask") or "/Decode" in image or image.get("/BitsPerComponent") != 8:
        return 0
    color_space = image.get("/ColorSpace")
    if isinstance(color_space, pikepdf.Name):
        return _COLOR_CHANNELS.get(str(color_space), 0)
    if isinstance(color_space, pikepdf.Array) and len(color_space) > 1:
        if color_space[0] == pikepdf.Name.ICCBased:
            count = int(color_space[1].get("/N", 0))
            return count if count in (1, 3) else 0
        return _COLOR_CHANNELS.get(str(color_space[0]), 0) if str(color_space[0]).startswith("/Cal") else 0
    return 0


def _page_images(page: pikepdf.Page) -> list[tuple[str, pikepdf.Object, int]]:
    """(name, image object, channels) of the images of a page whose contrast can be raised."""
    sources = _inherited(page, "/Resources")
    xobjects = sources.get("/XObject") if sources is not None else None
    if xobjects is None:
        return []
    images = []
    for name, pdf_object in xobjects.items():
        channels = _channels(pdf_object)
        if channels:
            images.append((name, pdf_object, channels))
    return images


def contrast_pages(file: Path) -> set[int]:
    """Numbers (from 1) of the pages that are scanned images and whose contrast can be raised in the PDF."""
    pages: set[int] = set()
    with pikepdf.open(file) as pdf:
        for number, page in enumerate(pdf.pages, start=1):
            x0, y0, x1, y1, _ = visible_area(page)
            area = (x1 - x0) / 72 * (y1 - y0) / 72 * _SCAN_FROM_DPI**2
            pixels = sum(int(b.get("/Width", 0)) * int(b.get("/Height", 0)) for _, b, _ in _page_images(page))
            if area > 0 and pixels >= area:
                pages.add(number)
    return pages


def enhance(pdf: pikepdf.Pdf, page: pikepdf.Page, stretch: Sequence[float]) -> None:
    """Raises the contrast of the images of a page: black and white point as a /Decode array on the image object.

    The image data stays as it is, byte for byte; the array only says how the samples are mapped to colour
    values when drawing. Image object and Resources are copied for this page first, so that an image that
    another page shows as well stays unchanged there. `page` must belong to `pdf`.
    """
    images = _page_images(page)
    if not images:
        return
    sources = pikepdf.Dictionary()
    for name, value in _inherited(page, "/Resources").items():
        sources[name] = value
    xobjects = pikepdf.Dictionary()
    for name, value in sources.XObject.items():
        xobjects[name] = value
    for name, image, channels in images:
        clone = pikepdf.Stream(pdf, image.read_raw_bytes())
        for key, value in image.items():
            if key != "/Length":
                clone[key] = value
        clone.Decode = pikepdf.Array(contrast.decode(stretch, channels))
        xobjects[name] = clone
    sources.XObject = xobjects
    page.obj.Resources = sources


def create_document(source: Path, pages: Sequence[tuple], dest: Path) -> None:
    """Writes a single document from (page_number, rotation[, crop[, deskew[, stretch]]]) tuples.

    The rotation is clockwise and is added to the existing rotation of the page. A crop limits the page to the
    cutout (MediaBox and CropBox): viewers only show that, the image data stays unchanged in the file. This is
    not suitable for redacting. `deskew` is the deskew angle (see straighten); the crop refers to the deskewed
    page as the preview shows it. `stretch` raises the contrast of a faint page (see enhance).
    """
    if not pages:
        raise ValueError("A document needs at least one page.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with pikepdf.open(source) as pdf, pikepdf.new() as new:
        for number, turn, *rest in pages:
            original = pdf.pages[number - 1]
            crop = rest[0] if rest else None
            deskew = rest[1] if len(rest) > 1 else 0.0
            stretch = rest[2] if len(rest) > 2 else None
            box = crop_box(visible_area(original), crop) if crop else None
            new.pages.append(original)
            page = new.pages[-1]
            if stretch:
                enhance(new, page, stretch)
            if deskew:
                straighten(page, deskew)  # before the crop: the rotation is around the centre of the whole page
            if box:
                levels = pikepdf.Array([round(w, 3) for w in box])
                page.obj.MediaBox = levels
                page.obj.CropBox = levels
                for name in ("/TrimBox", "/BleedBox", "/ArtBox"):  # would otherwise have to fit into the new page
                    if name in page.obj:
                        del page.obj[name]
            if turn % 360:
                page.rotate(turn % 360, relative=True)
        # Write under a different name first: the import does not recreate an existing file, so an abort in the
        # middle of writing must not leave half a file under the final name
        temp = dest.with_name(dest.name + ".tmp")
        try:
            new.save(temp)
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
