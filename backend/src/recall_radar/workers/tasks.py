"""Background jobs. The pipeline from the spec, in order:

    ingest_source  ->  extract_recall_fields (LLM)  ->  embed_recall  ->  rematch_inventory
    process_scan (OCR + LLM, per upload)                              ->  send_alerts

ingest_source, extract_recall_fields, rematch_inventory and send_alerts are real; the others are
placeholders for later weeks. Each step queues the next one when it changed something, and beat
re-runs extraction and alerts on a schedule to pick up anything a failure left behind.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from recall_radar.alerts import send_pending
from recall_radar.config import get_settings
from recall_radar.db import SessionLocal
from recall_radar.extract.run import EXTRACTED_SOURCES, extract_pending
from recall_radar.ingest.run import ingest
from recall_radar.matching import rematch
from recall_radar.models import RecallSource
from recall_radar.workers.celery_app import celery_app

log = logging.getLogger(__name__)


@celery_app.task
def ping() -> str:
    """Smoke test:
    celery -A recall_radar.workers.celery_app call recall_radar.workers.tasks.ping
    """
    return "pong"


@celery_app.task
def ingest_source(source: str, days: int = 7) -> dict:
    """Pull the last `days` days from one agency. Overlapping windows are safe: upserts are
    idempotent, and the overlap catches recalls the agency published late."""
    end = datetime.now(UTC).date()
    with SessionLocal() as db:
        run = ingest(db, RecallSource(source), end - timedelta(days=days), end)
    if run.new_recalls or run.updated_recalls:
        rematch_inventory.delay()  # vehicle recalls and already-extracted products match now
        if RecallSource(source) in EXTRACTED_SOURCES and get_settings().anthropic_api_key:
            extract_recall_fields.delay()
    return {
        "source": source,
        "fetched": run.fetched,
        "new": run.new_recalls,
        "updated": run.updated_recalls,
        "errors": run.errors,
    }


@celery_app.task
def extract_recall_fields(limit: int = 50) -> dict:
    """LLM-extract model, UPC, lots and dates for recalls not yet extracted (or changed since).
    Does nothing without an Anthropic key, so the schedule can run it everywhere."""
    if not get_settings().anthropic_api_key:
        log.info("extraction skipped: ANTHROPIC_API_KEY is not set")
        return {"skipped": "ANTHROPIC_API_KEY is not set"}
    with SessionLocal() as db:
        done, failed = extract_pending(db, limit=limit)
    if done:  # new product rows can match items that the ingest-time rematch could not
        rematch_inventory.delay()
    if done >= limit:  # a full batch: more may be waiting
        extract_recall_fields.delay(limit)
    return {"extracted": done, "failed": failed}


@celery_app.task
def rematch_inventory(item_id: str | None = None) -> dict:
    """Match one item (when it is added) or every item (after an ingest or extraction) against
    all recalls. Re-running is safe: matches are upserted and user-set statuses are kept."""
    with SessionLocal() as db:
        result = rematch(db, uuid.UUID(item_id) if item_id else None)
    if result.new:
        send_alerts.delay()
    return {"items": result.items, "matches": result.matches, "new": result.new}


@celery_app.task
def send_alerts(limit: int = 200) -> dict:
    """Email each user about their active matches that have not been alerted yet. Logs the
    message instead when no SMTP settings are configured. Re-running never alerts twice."""
    with SessionLocal() as db:
        result = send_pending(db, limit=limit)
    return {"sent": result.sent, "failed": result.failed}


# TODO(week 6): process_scan — OCR + vision LLM on an uploaded photo
# TODO(week 8): embed_recall / embed_item — pgvector embeddings
