"""Enhance faint print (dot matrix printers, carbon copies on coloured paper), without AI.

Measured on the preview image, with Pillow only: the colour of the paper and how dark the print is. If the print
is only grey, the page gets a black point and a white point. In between, values are stretched linearly per colour
channel: the black point becomes black, the white point white. The same calculation runs in four places: here for
blank page detection, skew and the AI image (apply), in the browser for the preview (contrastmodel.js) and in the
PDF as a /Decode array on the image object (decode, pdf_ops.enhance). The image data itself stays unchanged.

Two kinds of enhancement:
- "white": the paper becomes white. The white point sits at the dark end of the paper colour, so that blotchy
  coloured paper turns white as well. Best legibility; grey print on coloured paper gets a colour cast
  (bluish on yellow paper), as with any white balance.
- "paper": the paper keeps its colour, only the print becomes darker. Uneven paper gets blotchier,
  because everything darker than the mean paper colour is stretched.

Checked on real scans (2026-11-28): 14 batches, 444 pages; see MIN_GAIN below.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple, Protocol

from PIL import Image

KINDS = ("white", "paper", "off")

# Margin that does not count (feeder shadow, punch holes, staple marks)
_BORDER = 0.04
# A pixel must be this much darker than the paper to count as printed (grey values 0–255)
_BELOW_PAPER = 48
# Black point: grey value below which the darkest tenth of the printed pixels lies. Measured on the printed
# pixels instead of all pixels, so that an almost empty page with black print does not count as faint.
_DARKEST = 0.10
# White point for "white": value per channel below which only the darkest 5 % of the unprinted pixels lie
_PAPER_EDGE = 0.05
# Less printed area: nothing to measure. More: a photo or a dark page, the middle is not paper then.
_MIN_PRINTED = 0.0005
_MAX_PRINTED = 0.35
# Paper must be bright: the brightest channel and every single one (coloured paper has one darker channel)
_PAPER_BRIGHTEST = 200
_PAPER_EVERY = 128
# Limits of the stretch: highest black point and smallest distance between black and white point
_MAX_BLACK = 170
_MIN_DISTANCE = 40

# The print must be able to become at least this much darker (1.0 = not at all), otherwise the page is not faint.
# In 14 real batches (444 pages) normally printed pages were at 1.58 at most, faint ones from 1.76.
MIN_GAIN = 1.65


class Measurement(NamedTuple):
    """Measurements of a faint page, all 0–255."""

    black: int  # grey value from which the print should count as black
    paper: list[int]  # mean paper colour (R, G, B)
    white: list[int]  # dark end of the paper colour (R, G, B): white point for "white"


class _Values(Protocol):
    black: int
    paper: Sequence[int]
    white: Sequence[int]


def _percentile(hist: Sequence[int], ratio: float) -> int:
    """Smallest value up to which at least `ratio` of all counted pixels lie."""
    dest = sum(hist) * ratio
    subtotal = 0
    for value, count in enumerate(hist):
        subtotal += count
        if subtotal >= dest and subtotal > 0:
            return value
    return len(hist) - 1


def gain(black: int, paper: Sequence[int]) -> float:
    """How much the print is stretched: 2.0 means a difference of 50 grey levels becomes 100."""
    return 255.0 / max(1, max(paper) - black)


def measure(image: Image.Image, min_gain: float = MIN_GAIN) -> Measurement | None:
    """Measures a page.

    Returns the measurements if the print is faint, otherwise None (strong print, blank page, photo).
    """
    rgb = image.convert("RGB")
    width, height = rgb.size
    margin_x, margin_y = round(width * _BORDER), round(height * _BORDER)
    if width - 2 * margin_x < 8 or height - 2 * margin_y < 8:
        return None
    inside = rgb.crop((margin_x, margin_y, width - margin_x, height - margin_y))
    channels = inside.split()
    paper = [_percentile(channel.histogram(), 0.5) for channel in channels]
    if max(paper) < _PAPER_BRIGHTEST or min(paper) < _PAPER_EVERY:
        return None
    gray = inside.convert("L")
    hist = gray.histogram()
    from_index = max(0, _percentile(hist, 0.5) - _BELOW_PAPER)  # darker than this = printed
    printed = hist[:from_index]
    ratio = sum(printed) / sum(hist)
    if not _MIN_PRINTED <= ratio <= _MAX_PRINTED:
        return None
    black = min(_percentile(printed, _DARKEST), _MAX_BLACK, min(paper) - _MIN_DISTANCE)
    if black <= 0 or gain(black, paper) < min_gain:
        return None
    unprinted = gray.point(lambda value: 255 if value >= from_index else 0)
    white = [
        max(black + _MIN_DISTANCE, min(p, _percentile(channel.histogram(unprinted), _PAPER_EDGE)))
        for channel, p in zip(channels, paper, strict=True)
    ]
    return Measurement(black, paper, white)


def levels(faint: _Values | None, kind: str) -> list[float] | None:
    """[black, white_r, white_g, white_b] for the stretch, or None (not faint or switched off).

    Per channel: out = (in - black) / (white - black), clamped to 0 to 1.
    """
    if faint is None or kind not in ("white", "paper"):
        return None
    black = faint.black
    if kind == "white":
        return [float(black), *(float(w) for w in faint.white)]
    # Paper colour stays: the white point is so far above the paper that the paper maps onto itself
    return [float(black), *(round(black + (p - black) * 255.0 / p, 1) for p in faint.paper)]


def _table(black: float, white: float) -> list[int]:
    span = max(1e-6, white - black)
    return [max(0, min(255, round((value - black) * 255.0 / span))) for value in range(256)]


def apply(image: Image.Image, values: Sequence[float] | None) -> Image.Image:
    """The image with stretched contrast (RGB). Without values the image itself."""
    if not values:
        return image
    black, *white = values
    table = [entry for w in white for entry in _table(black, w)]
    return image.convert("RGB").point(table)


def decode(values: Sequence[float], channels: int) -> list[float]:
    """The /Decode array for an image with 8 bits per channel: [min, max] per channel, relative to samples 0 and 255.

    The values lie outside 0 to 1; whatever exceeds that range when drawing is clamped. A greyscale image
    gets the white point of the luminance.
    """
    black, red, green, blue = values
    white = [red, green, blue] if channels == 3 else [0.299 * red + 0.587 * green + 0.114 * blue]
    item: list[float] = []
    for w in white:
        span = max(1e-6, w - black)
        item += [round(-black / span, 4), round((255.0 - black) / span, 4)]
    return item
