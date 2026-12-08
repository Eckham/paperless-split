"""Cleaning up old batches."""

from __future__ import annotations

from datetime import datetime, timedelta

from ..config import Settings
from ..models import BatchStatus
from ..store import BatchMissing, Store

# --- Cleaning up -----------------------------------------------------------


def clean_up(store: Store, settings: Settings, now: datetime | None = None, immediately: bool = False) -> int:
    """Deletes imported batches after the retention period (or all imported ones if immediately=True)."""
    now = now or datetime.now().astimezone()
    limit = now - timedelta(days=settings.retention_days)
    deleted = 0
    for batch in store.all():
        if batch.status != BatchStatus.IMPORTED or batch.imported_at is None:
            continue
        if immediately or batch.imported_at < limit:
            try:
                store.delete(batch.id)
                deleted += 1
            except BatchMissing:
                continue
    return deleted
