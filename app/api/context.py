"""What every route needs: settings, store, worker and inbox folder, handed in with `Depends`."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from PIL import Image

from .. import jobs
from ..config import Settings
from ..imaging.blank import content_box
from ..inbox import Inbox
from ..messages import M
from ..models import Batch, BatchStatus, DocStatus, group_pages, is_uncertain
from ..store import Store


@dataclass
class AppContext:
    """The objects of one app instance; create_app puts it into `app.state.ctx`."""

    settings: Settings
    store: Store
    worker: jobs.Worker
    inbox: Inbox | None
    # Result of the last connection check and when it ran (time.monotonic)
    connection_cache: dict[str, Any] = field(default_factory=lambda: {"when": 0.0, "value": None})
    # Model and capacity of the scanner do not change: read once
    scanner_device: dict[str, Any] = field(default_factory=dict)

    def summary(self, batch: Batch) -> dict[str, Any]:
        """Key figures of a batch for lists and headers."""
        return summary(batch, self.settings)

    def details(self, batch_id: str) -> dict[str, Any]:
        """Full state of a batch with its key figures."""
        batch = self.store.load(batch_id)
        return {**batch.model_dump(mode="json"), "metrics": self.summary(batch)}

    def load_in_status(self, batch_id: str, *allowed: BatchStatus) -> Batch:
        """Loads the batch; 409 if it is not in one of the allowed states."""
        batch = self.store.load(batch_id)
        if batch.status not in allowed:
            raise HTTPException(409, M("batch.wrong_state"))
        return batch


def get_context(request: Request) -> AppContext:
    """The context of the app that handles this request."""
    return request.app.state.ctx


Ctx = Annotated[AppContext, Depends(get_context)]


def summary(batch: Batch, settings: Settings) -> dict[str, Any]:
    """Key figures of a batch for lists and headers."""
    if batch.documents:
        doc_total = len(batch.documents)
        pages_active = sum(len(d.pages) for d in batch.documents)
    else:
        valid = [g for g in group_pages(batch.pages) if not g[0].excluded and any(not s.removed for s in g)]
        doc_total = len(valid)
        pages_active = sum(1 for g in valid for s in g if not s.removed)
    deletion = batch.imported_at + timedelta(days=settings.retention_days) if batch.imported_at else None
    return {
        "id": batch.id,
        "name": batch.name,
        "mode": batch.mode,
        "created": batch.created,
        "status": batch.status,
        "error": batch.error,
        "source": batch.source,
        "source_file": batch.source_file,
        "pages_total": len(batch.pages) or sum(batch.source_pages) or (batch.scan.pages() if batch.scan else 0),
        "bundles": sum(1 for b in batch.scan.bundles if b.is_complete(batch.mode)) if batch.scan else 0,
        "scan_running": bool(batch.scan and batch.scan.run.running),
        "pages_active": pages_active,
        "deleted": sum(1 for s in batch.pages if s.removed),
        "documents": doc_total,
        "uncertain": sum(1 for i, s in enumerate(batch.pages) if i > 0 and not s.removed and is_uncertain(s)),
        "imported": sum(1 for d in batch.documents if d.status == DocStatus.IMPORTED),
        "problems": sum(1 for d in batch.documents if d.status in (DocStatus.DUPLICATE, DocStatus.FAILED)),
        "progress": batch.progress,
        # What the AI has cost for this batch: the split and, if it ran, the sort
        "ai_cost_usd": round(batch.ai.cost_usd + (batch.sort.cost_usd if batch.sort else 0.0), 4),
        "sort_running": bool(batch.sort and batch.sort.running),
        "ai_error": batch.ai.error,
        "imported_at": batch.imported_at,
        "deletion_at": deletion,
    }


def content_of(file: Path) -> dict[str, Any]:
    """Suggestion for the crop: frame around the content of the page, None if there is nothing to cut off."""
    if not file.is_file():
        raise HTTPException(404)
    with Image.open(file) as image:
        image.draft("L", (800, 800))  # decode the JPEG downscaled right away
        return {"crop": content_box(image)}
