"""Load an agency's full history once, in yearly windows.

Why windows: CPSC has no paging (one huge request times out) and openFDA can't page past
25,000 records. Each window is its own ingestion_run, so a failed year can be retried on
its own, and `resume=True` skips years that already loaded cleanly.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from recall_radar.ingest.run import ingest
from recall_radar.models import IngestionRun, RecallSource

log = logging.getLogger(__name__)

# Earliest year each API has useful data for. NHTSA's file starts in 2010 by construction.
FIRST_YEAR = {RecallSource.cpsc: 1973, RecallSource.fda: 2004, RecallSource.nhtsa: 2010}


@dataclass
class BackfillResult:
    windows: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)
    fetched: int = 0
    new: int = 0
    updated: int = 0


def year_windows(first_year: int, today: date) -> list[tuple[date, date]]:
    return [(date(y, 1, 1), min(date(y, 12, 31), today)) for y in range(first_year, today.year + 1)]


def _done(db: Session, source: RecallSource, start: date, end: date) -> bool:
    return (
        db.scalar(
            select(IngestionRun.id).where(
                IngestionRun.source == source,
                IngestionRun.errors == 0,
                IngestionRun.finished_at.is_not(None),
                IngestionRun.notes == f"window {start}..{end}",
            )
        )
        is not None
    )


def backfill(
    db: Session,
    source: RecallSource,
    *,
    since_year: int | None = None,
    resume: bool = True,
    today: date | None = None,
    client: httpx.Client | None = None,
    nhtsa_file: Path | None = None,
    progress: Callable[[str], None] = print,
) -> BackfillResult:
    today = today or datetime.now(UTC).date()
    result = BackfillResult()

    if source is RecallSource.nhtsa:
        # One file holds everything, so there's one window.
        windows = [(date(since_year or FIRST_YEAR[source], 1, 1), today)]
    else:
        windows = year_windows(since_year or FIRST_YEAR[source], today)

    for start, end in windows:
        if resume and end < today and _done(db, source, start, end):
            result.skipped += 1
            continue
        run = ingest(db, source, start, end, client=client, nhtsa_file=nhtsa_file)
        result.windows += 1
        result.fetched += run.fetched
        result.new += run.new_recalls
        result.updated += run.updated_recalls
        if run.errors:
            result.failed.append(f"{start.year}: {run.notes}")
        progress(
            f"{source.value} {start}..{end}: fetched {run.fetched}, {run.new_recalls} new, "
            f"{run.updated_recalls} updated" + (" FAILED" if run.errors else "")
        )
    return result
