"""Blank page detection (share of dark area, ignoring the margin) and the frame around the content of a page."""

from __future__ import annotations

from PIL import Image, ImageFilter

# Margin that is not counted (feeder shadow, punch holes, staple marks)
_BORDER = 0.05
# Grey value below which a pixel counts as "dark" (0 = black, 255 = white).
# Print showing through from the other side is usually well above it.
_DARK_FROM = 160
# Downscale before counting: averages single specks of dust away
_EDGE = 400


def dark_share(image: Image.Image) -> float:
    """Share of dark pixels (0.0 to 1.0) inside the page."""
    gray = image.convert("L")
    width, height = gray.size
    gray = gray.crop(
        (int(width * _BORDER), int(height * _BORDER), int(width * (1 - _BORDER)), int(height * (1 - _BORDER)))
    )
    gray.thumbnail((_EDGE, _EDGE), Image.Resampling.BOX)
    hist = gray.histogram()
    total = sum(hist)
    return sum(hist[:_DARK_FROM]) / total if total else 0.0


def is_blank(ratio: float, threshold: float) -> bool:
    """Tells whether a page with this share of dark pixels counts as blank."""
    return ratio < threshold


# --- Detect content (suggestion for the crop) --------------------------------

# Brighter than for blank page detection: faint print and paper edges are content too
_CONTENT_FROM = 215
# Outermost margin that does not count: shadow of the glass edge and the lid
_EDGE_OUTER = 0.012
# Padding around the detected content
_MARGIN = 0.015
# If the content covers almost the whole page, there is nothing to cut off
_ALMOST_ALL = 0.9


def content_box(image: Image.Image) -> list[float] | None:
    """Frame around the non-white content as [left, top, right, bottom] in fractions 0..1.

    None if the page is blank or the content fills (almost) the whole page.
    """
    gray = image.convert("L")
    gray.thumbnail((_EDGE, _EDGE), Image.Resampling.BOX)
    width, height = gray.size
    mask = gray.point(lambda value: 255 if value < _CONTENT_FROM else 0)
    # Single specks (dust on the glass) disappear, connected content stays
    mask = mask.filter(ImageFilter.MinFilter(3))
    margin_x, margin_y = max(1, round(width * _EDGE_OUTER)), max(1, round(height * _EDGE_OUTER))
    inside = mask.crop((margin_x, margin_y, width - margin_x, height - margin_y))
    box = inside.getbbox()
    if box is None:
        return None
    left = max(0.0, (box[0] + margin_x) / width - _MARGIN)
    top = max(0.0, (box[1] + margin_y) / height - _MARGIN)
    right = min(1.0, (box[2] + margin_x) / width + _MARGIN)
    bottom = min(1.0, (box[3] + margin_y) / height + _MARGIN)
    if (right - left) * (bottom - top) >= _ALMOST_ALL:
        return None
    return [round(left, 4), round(top, 4), round(right, 4), round(bottom, 4)]


def crop_image(image: Image.Image, crop: list[float] | None) -> Image.Image:
    """The cutout of an image (fractions as in content_box). Without a crop the image itself."""
    if not crop:
        return image
    width, height = image.size
    left, top, right, bottom = crop
    box = (round(left * width), round(top * height), round(right * width), round(bottom * height))
    if box[2] - box[0] < 1 or box[3] - box[1] < 1:
        return image
    return image.crop(box)
