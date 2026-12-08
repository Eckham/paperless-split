"""Bodies of the API calls, apart from the review (models.ReviewInput, applied by the model's own rules)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..models import NAME_MAX, Crop, ScanSource, Side, TagMode, validate_crop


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
