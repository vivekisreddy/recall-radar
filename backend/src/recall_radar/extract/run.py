"""Run an extractor over recalls that haven't been extracted yet (extracted_at IS NULL)."""

import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from recall_radar.extract import regex
from recall_radar.extract.apply import apply_extraction
from recall_radar.extract.grounding import ground
from recall_radar.extract.llm import Extractor, Usage
from recall_radar.extract.schema import Extraction
from recall_radar.extract.text import source_text
from recall_radar.models import Recall, RecallSource

log = logging.getLogger(__name__)

EXTRACTABLE = (RecallSource.cpsc, RecallSource.fda)


@dataclass
class ExtractResult:
    recalls: int = 0
    products: int = 0
    dropped_identifiers: int = 0
    errors: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


class RegexExtractor:
    name = regex.NAME

    def extract(self, text: str) -> tuple[Extraction, Usage]:
        return regex.extract(text), Usage()


def pending_query(sources: tuple[RecallSource, ...] = EXTRACTABLE, limit: int | None = None):
    q = (
        select(Recall)
        .where(Recall.extracted_at.is_(None), Recall.source.in_(sources))
        .order_by(Recall.recall_date.desc().nulls_last(), Recall.id)
        .options(selectinload(Recall.products))
    )
    return q.limit(limit) if limit else q


def count_pending(db: Session, sources: tuple[RecallSource, ...] = EXTRACTABLE) -> int:
    return db.scalar(
        select(func.count())
        .select_from(Recall)
        .where(Recall.extracted_at.is_(None), Recall.source.in_(sources))
    )


def _product_name(recall: Recall) -> str:
    return recall.title[:120]


def extract_one(recall: Recall, extractor: Extractor) -> tuple[int, int, Usage]:
    text = source_text(recall.source, recall.raw)
    extraction, usage = extractor.extract(text)
    if isinstance(extractor, RegexExtractor):
        for p in extraction.products:
            p.product_name = _product_name(recall)
    clean, dropped = ground(extraction, text)
    if dropped.total:
        log.info(
            "dropped ungrounded identifiers",
            extra={"recall": recall.source_id, "dropped": dropped.total},
        )
    products = apply_extraction(recall, clean, extractor.name)
    return products, dropped.total, usage


def extract_pending(
    db: Session,
    extractor: Extractor,
    *,
    sources: tuple[RecallSource, ...] = EXTRACTABLE,
    limit: int | None = None,
    commit_every: int = 50,
) -> ExtractResult:
    result = ExtractResult()
    recalls = db.scalars(pending_query(sources, limit)).all()
    for i, recall in enumerate(recalls, 1):
        try:
            products, dropped, usage = extract_one(recall, extractor)
        except Exception as exc:  # one bad notice must not stop a 20K run
            result.errors.append(f"{recall.source.value}:{recall.source_id}: {exc}"[:300])
            log.warning("extraction failed", extra={"recall": recall.source_id, "error": str(exc)})
            continue
        result.recalls += 1
        result.products += products
        result.dropped_identifiers += dropped
        result.usage += usage
        if i % commit_every == 0:
            db.commit()
    db.commit()
    return result


# ---- Message Batches: the one-off backfill at half price ----------------------------------

BATCH_SIZE = 10_000  # well under the API's per-batch limits; small enough to retry


def submit_batches(
    db: Session,
    client,
    model: str,
    *,
    sources: tuple[RecallSource, ...] = EXTRACTABLE,
    limit: int | None = None,
) -> list[str]:
    """Send every pending recall to Message Batches. Returns batch ids for collect_batch."""
    from recall_radar.extract.llm import batch_requests

    recalls = db.scalars(pending_query(sources, limit)).all()
    ids = []
    for start in range(0, len(recalls), BATCH_SIZE):
        chunk = recalls[start : start + BATCH_SIZE]
        requests = batch_requests(model, ((str(r.id), source_text(r.source, r.raw)) for r in chunk))
        batch = client.messages.batches.create(requests=requests)
        ids.append(batch.id)
    return ids


def collect_batch(db: Session, client, batch_id: str, model: str) -> ExtractResult | str:
    """Apply a finished batch. Returns its processing_status instead if it isn't done yet."""
    from recall_radar.extract.llm import parse_batch_results

    batch = client.messages.batches.retrieve(batch_id)
    if batch.processing_status != "ended":
        return batch.processing_status
    result = ExtractResult()
    for r in parse_batch_results(client.messages.batches.results(batch_id)):
        result.usage += r.usage
        recall = db.get(Recall, uuid.UUID(r.custom_id))
        if recall is None:
            continue
        if r.extraction is None:
            result.errors.append(f"{recall.source_id}: {r.error}")
            continue
        clean, dropped = ground(r.extraction, source_text(recall.source, recall.raw))
        result.products += apply_extraction(recall, clean, model)
        result.dropped_identifiers += dropped.total
        result.recalls += 1
    db.commit()
    return result
