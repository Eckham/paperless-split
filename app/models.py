"""Data model: batches, pages, documents.

Stored as state.json per batch and handed to the interface as JSON.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .contrast import levels
from .messages import M, Message, Text

Confidence = Literal["high", "medium", "low"]
# Contrast of a faint page: paper becomes white, paper colour stays, no enhancement (see app/contrast.py)
ContrastKind = Literal["white", "paper", "off"]
TagMode = Literal["manual", "auto", "none"]
Rotation = Literal[0, 90, 180, 270]
Side = Literal["front", "back"]
ScanSource = Literal["feeder", "flatbed"]
# Crop of a page: [left, top, right, bottom] as fractions 0..1 of the page as the preview image shows it
Crop = list[float]
CROP_MIN = 0.05  # smallest width and height of a crop

REASON_BLANK = "blank"
REASON_SEPARATOR = "separator"
TITLE_MAX = 200
NAME_MAX = 120  # length of a batch name


def part_name(name: str, taken: Collection[str]) -> str:
    """Name for a divided-off batch.

    The previous name with the suffix "(Part n)" in the language of the instance, n from 2 and not taken yet.
    """
    base_name = re.sub(r" \((Teil|Part) \d+\)$", "", name.strip())
    word = str(M("batch.part"))
    number = 2
    while True:
        extra = f" ({word} {number})"
        candidate = base_name[: NAME_MAX - len(extra)].rstrip() + extra
        if candidate not in taken:
            return candidate
        number += 1


def validate_crop(values: list[float] | None) -> Crop | None:
    """Validates and rounds a crop. Returns None for "whole page". Raises ValueError for nonsense."""
    if values is None:
        return None
    if len(values) != 4:
        raise ValueError(M("crop.four_values"))
    left, top, right, bottom = (round(float(w), 4) for w in values)
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError(M("crop.outside"))
    if right - left < CROP_MIN or bottom - top < CROP_MIN:
        raise ValueError(M("crop.too_small"))
    if left <= 0.001 and top <= 0.001 and right >= 0.999 and bottom >= 0.999:
        return None
    return [left, top, right, bottom]


class BatchStatus(StrEnum):
    """Where a batch stands, from scanning to the import into Paperless."""

    SCAN = "scan"  # being read at the scanner (only batches with source = "scanner")
    PREPARING = "preparing"  # merging, preview images, blank pages
    ANALYZING = "analyzing"  # AI suggests split points
    REVIEW = "review"  # waiting for the user's review
    IMPORTING = "importing"  # documents are on their way to Paperless
    IMPORTED = "imported"  # everything is in Paperless (or rejected as a duplicate)
    FAILED = "failed"  # preparation failed, batch unusable


class DocStatus(StrEnum):
    """Where a single document stands during the import."""

    WAITING = "waiting"
    RUNNING = "running"
    IMPORTED = "imported"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class AiHint(BaseModel):
    """The AI's verdict on the spot before a page."""

    confidence: Confidence
    reason: str
    ok: bool = False  # confirmed by the user or settled by an action


class Faint(BaseModel):
    """Measurements of a page with faint print (app/contrast.py), all 0–255."""

    black: int  # grey value from which the print should count as black
    paper: list[int]  # mean paper colour (R, G, B)
    white: list[int]  # dark end of the paper colour (R, G, B): white point if the paper is to become white


class Page(BaseModel):
    """A page of the merged PDF. The order in Batch.pages is the reading order."""

    id: int  # page number in merged.pdf, 1-based, never changes
    rotation: Rotation = 0  # additional clockwise rotation
    removed: bool = False  # marked for deletion
    removed_reason: str = ""
    doc_start: bool = False  # starts a new document
    title: str = ""  # title of the document that starts here
    excluded: bool = False  # the document that starts here is not imported
    ai: AiHint | None = None
    dark_ratio: float | None = None  # share of dark area from blank page detection
    crop: Crop | None = None  # crop, relative to the page before the user's rotation
    # Measured skew: counter-clockwise rotation in degrees that straightens the page. 0 = not skewed or outside
    # the range that is deskewed. The value comes from the preparation and never changes.
    skew: float = 0.0
    deskew: bool = True  # apply the deskewing (can be switched off per page in the review)

    # Faint print: measurements from the preparation (None = not faint), never change
    faint: Faint | None = None
    contrast: ContrastKind = "white"  # how a faint page is enhanced (selectable per page in the review)

    def deskew_angle(self) -> float:
        """Angle by which the page is actually deskewed."""
        return self.skew if self.deskew else 0.0

    def stretch(self) -> list[float] | None:
        """Black and white points with which the contrast of the page is actually raised, or None."""
        return levels(self.faint, self.contrast)


class Document(BaseModel):
    """A document of the import, fixed when the import starts."""

    no: int
    title: str
    pages: list[int]
    rotations: list[int]
    crops: list[Crop | None] = Field(default_factory=list)  # empty = no crop (older batches)
    deskews: list[float] = Field(default_factory=list)  # deskew angle per page in degrees, empty = none
    # Contrast per page: [black, white_r, white_g, white_b] or None, empty = no page is enhanced
    contrasts: list[list[float] | None] = Field(default_factory=list)
    status: DocStatus = DocStatus.WAITING
    task_id: str = ""
    paperless_id: int | None = None
    message: Text = ""


class Progress(BaseModel):
    """Progress of a background step, for the progress bar in the interface."""

    step: str = ""
    done: int = 0
    total: int = 0


class AiState(BaseModel):
    """Model, token usage, cost and error of the AI work on a batch."""

    provider: str = ""  # value of AI_PROVIDER at the time; empty in batches from before there was a choice
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    error: Text = ""
    finished: bool = False


class MovedPage(BaseModel):
    """A page the AI sort has put in a different place."""

    id: int
    reason: Text = ""  # feature that tipped the scales according to the AI; empty if it named none


class RotatedPage(BaseModel):
    """A page the AI sort has turned upright."""

    id: int
    degrees: int  # clockwise rotation: 180 = was upside down, 90 or 270 = was sideways


class SortState(BaseModel):
    """The AI sort of a batch (app/sorter.py): the request, the result and the state before."""

    running: bool = False  # scheduled or in progress; after a restart the sort is repeated
    # Only a range is sorted: the pages (Page.id) of the range in the order before the sort.
    # Empty = the whole batch.
    page_range: list[int] = Field(default_factory=list)
    # The range is sorted, the split points in it have not been suggested again yet (running or interrupted)
    analysis_pending: bool = False
    # State before the sort, for "Undo sorting". Empty if nothing changed.
    before: list[Page] = Field(default_factory=list)
    before_suggestion: list[Page] = Field(default_factory=list)
    before_ai: AiState | None = None
    moved: list[MovedPage] = Field(default_factory=list)
    rotated: list[RotatedPage] = Field(default_factory=list)
    unchanged: bool = False  # the AI moved nothing and rotated nothing
    cost_usd: float = 0.0  # the sort; for a range also the analysis of the split points afterwards
    error: Text = ""
    # The range is sorted, but the AI could not suggest the split points in it afterwards
    split_error: Text = ""


class Bundle(BaseModel):
    """One load of the feeder: page count of the front sides and, in mode "two_pass", of the back sides.

    A bundle from the flatbed keeps its pages in reading order under "front" and never has back sides.
    """

    front: int = 0
    back: int = 0
    flatbed: bool = False

    def is_complete(self, mode: str) -> bool:
        """Tells whether the bundle has all its sides for the scan `mode` ("single" or "two_pass")."""
        return self.front > 0 and (mode == "single" or self.flatbed or self.back == self.front)


class ScanRun(BaseModel):
    """The running or most recently finished pass at the scanner."""

    side: Side = "front"
    source: ScanSource = "feeder"
    running: bool = False
    cancel: bool = False  # the user's wish, takes effect after the current page
    # How the pass ended: "" = without a problem, otherwise empty, busy, jam, unreachable, cancelled, limit, error
    outcome: str = ""
    message: Text = ""


class ScanState(BaseModel):
    """Scan of a batch in bundles. Only the last bundle can still be changed."""

    color: bool = True
    dpi: int = 300
    bundles: list[Bundle] = Field(default_factory=list)
    run: ScanRun = Field(default_factory=ScanRun)
    # Crops of scanned pages, key "bundle/side/page" (see scan_key)
    crops: dict[str, Crop] = Field(default_factory=dict)

    def pages(self) -> int:
        """Number of pages scanned so far, over all bundles."""
        return sum(b.front + b.back for b in self.bundles)


class Batch(BaseModel):
    """A batch of scanned pages on its way to Paperless; stored as state.json (see docs/state-format.md)."""

    # Version of the stored layout (state.json); increases when older files have to be converted
    schema_version: int = 1
    id: str
    name: str
    mode: Literal["two_pass", "single"]
    back_reversed: bool = True
    # upload = uploaded in the interface, scanner = scanned via eSCL, inbox = file from the inbox folder
    source: Literal["upload", "scanner", "inbox"] = "upload"
    source_file: str = ""  # name of the file in the inbox folder (only source = "inbox")
    # Size and modification time of that file ("bytes:ns"): tells after a crash that it has already been taken
    source_stamp: str = ""
    scan: ScanState | None = None
    created: datetime
    status: BatchStatus = BatchStatus.PREPARING
    error: Text = ""
    source_pages: list[int] = Field(default_factory=list)  # page count per uploaded file
    blank_detected: int = 0
    pages: list[Page] = Field(default_factory=list)
    # State right after the AI analysis, for "Reset to AI suggestion"
    suggestion: list[Page] = Field(default_factory=list)
    documents: list[Document] = Field(default_factory=list)
    progress: Progress = Field(default_factory=Progress)
    ai: AiState = Field(default_factory=AiState)
    sort: SortState | None = None  # None = this batch has never been sorted
    tag_mode: TagMode = "manual"
    # Language of the AI reasons (app/messages.py: LANGUAGES): that of the interface when creating, sorting or
    # re-analysing; batches from the inbox folder get DEFAULT_LANGUAGE
    language: str = "de"
    imported_at: datetime | None = None


class PageInput(BaseModel):
    """Review state of a page as the interface saves it."""

    id: int
    rotation: Rotation = 0
    removed: bool = False
    removed_reason: str = Field(default="", max_length=40)
    doc_start: bool = False
    title: str = Field(default="", max_length=TITLE_MAX)
    excluded: bool = False
    ai_ok: bool = False
    crop: Crop | None = None
    deskew: bool = True
    contrast: ContrastKind = "white"

    @field_validator("crop")
    @classmethod
    def _crop(cls, value: list[float] | None) -> Crop | None:
        return validate_crop(value)


class ReviewInput(BaseModel):
    """API: the user's review of all pages of a batch."""

    pages: list[PageInput]


class SortInput(BaseModel):
    """Range for the AI sort: first and last page (Page.id). Without values the whole batch."""

    from_page: int | None = None
    to_page: int | None = None


class DivideInput(BaseModel):
    """Divide a batch: the page `before_page` (Page.id) becomes the first page of the new batch."""

    before_page: int


class ImportInput(BaseModel):
    """API: start the import, with how tags are assigned in Paperless."""

    tag_mode: TagMode


class NameInput(BaseModel):
    """API: rename a batch."""

    name: str = Field(max_length=NAME_MAX)


class ScanCreateInput(BaseModel):
    """API: create a batch that is filled at the scanner."""

    name: str = Field(max_length=NAME_MAX)
    mode: Literal["two_pass", "single"]
    back_reversed: bool = True
    color: bool | None = None  # None = default from the settings
    dpi: Literal[200, 300] | None = None


class ScanStartInput(BaseModel):
    """API: start a scan pass for one side, from the feeder or the flatbed."""

    side: Side
    source: ScanSource = "feeder"


class ScanDiscardInput(BaseModel):
    """API: discard back sides, the last page or the last bundle (see jobs.discard_scan)."""

    what: Literal["back", "bundle", "page"]


class CropInput(BaseModel):
    """API: crop of a scanned page, or None to remove the crop."""

    crop: Crop | None = None

    @field_validator("crop")
    @classmethod
    def _crop(cls, value: list[float] | None) -> Crop | None:
        return validate_crop(value)


def scan_key(bundle: int, side: str, page: int) -> str:
    """Key of a scanned page in ScanState.crops."""
    return f"{bundle}/{side}/{page}"


def scan_begin(batch: Batch, side: Side, source: ScanSource = "feeder") -> int:
    """Determines which bundle the next pass scans into and returns its number (from 1).

    Feeder, front sides: a complete bundle is finished, after that a new one begins. If the back sides are
    still missing entirely, further front sides are appended (for instance after a paper jam). Back sides always
    belong to the last bundle. Flatbed: every page is appended in reading order to the last flatbed bundle; after
    a bundle from the feeder a new one begins. Raises ValueError with a message for the user if this is impossible.
    """
    scan = batch.scan
    if scan is None:
        raise ValueError(M("scan.no_scan"))
    latest = scan.bundles[-1] if scan.bundles else None
    empty = latest is not None and latest.front == 0 and latest.back == 0
    if source == "flatbed":
        if side != "front":
            raise ValueError(M("scan.flatbed_front_only"))
        if latest is None or (not latest.flatbed and not empty and latest.is_complete(batch.mode)):
            scan.bundles.append(Bundle(flatbed=True))
        elif empty:
            latest.flatbed = True
        elif not latest.flatbed:
            raise ValueError(M("scan.feeder_bundle_open"))
        return len(scan.bundles)
    if empty:
        latest.flatbed = False  # an empty bundle accepts any source
    if side == "back":
        if batch.mode != "two_pass":
            raise ValueError(M("scan.simplex"))
        if latest is not None and latest.flatbed:
            raise ValueError(M("scan.flatbed_no_back"))
        if latest is None or latest.front == 0:
            raise ValueError(M("scan.front_first"))
        if latest.back >= latest.front:
            raise ValueError(M("scan.back_complete"))
        return len(scan.bundles)
    if latest is None or latest.is_complete(batch.mode):
        scan.bundles.append(Bundle())
    elif latest.back > 0:
        raise ValueError(M("scan.sides_mismatch"))
    return len(scan.bundles)


def scan_obstacle(batch: Batch) -> Message | None:
    """Reason why the scan cannot be finished yet. None if everything fits."""
    scan = batch.scan
    if scan is None:
        return M("scan.no_scan")
    if scan.run.running:
        return M("scan.still_running")
    occupied = [b for b in scan.bundles if b.front or b.back]
    if not occupied:
        return M("scan.nothing_scanned")
    for no, b in enumerate(scan.bundles, start=1):
        if (b.front or b.back) and not b.is_complete(batch.mode):
            return M("scan.bundle_incomplete", no=no, front=b.front, back=b.back)
    return None


def group_pages(pages: list[Page]) -> list[list[Page]]:
    """Splits the pages into documents at the split points. The first page always starts a document."""
    groups: list[list[Page]] = []
    for i, page in enumerate(pages):
        if i == 0 or page.doc_start:
            groups.append([])
        groups[-1].append(page)
    return groups


def is_uncertain(page: Page) -> bool:
    """Tells whether the AI was unsure about the split before this page and the user has not confirmed it yet."""
    return page.ai is not None and page.ai.confidence != "high" and not page.ai.ok


def build_documents(pages: list[Page]) -> list[Document]:
    """Documents for the import: without excluded documents, without deleted pages, without empty documents."""
    documents: list[Document] = []
    for group in group_pages(pages):
        kept = [s for s in group if not s.removed]
        if group[0].excluded or not kept:
            continue
        no = len(documents) + 1
        documents.append(
            Document(
                no=no,
                title=group[0].title.strip(),
                pages=[s.id for s in kept],
                rotations=[s.rotation for s in kept],
                crops=[s.crop for s in kept],
                deskews=[s.deskew_angle() for s in kept],
                contrasts=[s.stretch() for s in kept],
            )
        )
    return documents


def apply_review(batch: Batch, payload: ReviewInput) -> None:
    """Applies the review state from the interface. The pages must be exactly those of the batch (any order)."""
    known = {s.id: s for s in batch.pages}
    ids = [e.id for e in payload.pages]
    if len(ids) != len(set(ids)) or set(ids) != set(known):
        raise ValueError(M("review.pages_mismatch"))
    new: list[Page] = []
    for i, e in enumerate(payload.pages):
        old = known[e.id]
        ai = old.ai.model_copy(update={"ok": e.ai_ok}) if old.ai else None
        starts = e.doc_start or i == 0
        new.append(
            Page(
                id=e.id,
                rotation=e.rotation,
                removed=e.removed,
                removed_reason=e.removed_reason if e.removed else "",
                doc_start=starts,
                title=e.title.strip() if starts else "",
                excluded=e.excluded if starts else False,
                ai=ai,
                dark_ratio=old.dark_ratio,
                crop=e.crop,
                skew=old.skew,
                deskew=e.deskew,
                faint=old.faint,
                contrast=e.contrast,
            )
        )
    batch.pages = new
