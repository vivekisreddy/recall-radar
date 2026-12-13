"""Pull a date window from one agency, upsert it, and log the run to ingestion_runs."""

import logging
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from recall_radar.config import get_settings
from recall_radar.ingest.upsert import upsert_recalls
from recall_radar.models import IngestionRun, RecallSource
from recall_radar.sources import cpsc, nhtsa_flat, openfda
from recall_radar.sources.base import NormalizedRecall, http_client

log = logging.getLogger(__name__)


def _fetch(
    source: RecallSource,
    start: date,
    end: date,
    client: httpx.Client | None = None,
    nhtsa_file: Path | None = None,
) -> tuple[int, list[NormalizedRecall]]:
    if source is RecallSource.cpsc:
        raw = cpsc.fetch(start, end, client=client)
        return len(raw), [cpsc.normalize(r) for r in raw]

    if source is RecallSource.fda:
        api_key = get_settings().openfda_api_key
        rows: list[dict] = []
        with http_client(client) as c:
            for endpoint in openfda.ENDPOINTS:
                rows += openfda.fetch_window(endpoint, start, end, api_key=api_key, client=c)
        return len(rows), [openfda.normalize(r) for r in rows]

    # NHTSA has no date-window API: read the bulk file and keep campaigns touched since `start`.
    if nhtsa_file is not None:
        return nhtsa_flat.load(nhtsa_file, since=start)
    with tempfile.TemporaryDirectory() as tmp:
        path = nhtsa_flat.download(Path(tmp) / "FLAT_RCL_POST_2010.zip", client=client)
        return nhtsa_flat.load(path, since=start)


def ingest(
    db: Session,
    source: RecallSource,
    start: date,
    end: date,
    *,
    client: httpx.Client | None = None,
    nhtsa_file: Path | None = None,
) -> IngestionRun:
    run = IngestionRun(source=source, notes=f"window {start}..{end}")
    db.add(run)
    db.commit()
    try:
        fetched, items = _fetch(source, start, end, client=client, nhtsa_file=nhtsa_file)
        result = upsert_recalls(db, items)
        run.fetched = fetched
        run.new_recalls = result.new
        run.updated_recalls = result.updated
    except Exception as exc:
        db.rollback()
        run.errors = 1
        run.notes = f"window {start}..{end}; {type(exc).__name__}: {exc}"[:2000]
        log.exception("ingest failed", extra={"source": source.value})
    run.finished_at = datetime.now(UTC)
    db.commit()
    log.info(
        "ingest finished",
        extra={
            "source": source.value,
            "window": f"{start}..{end}",
            "fetched": run.fetched,
            "new": run.new_recalls,
            "updated": run.updated_recalls,
            "errors": run.errors,
        },
    )
    return run
