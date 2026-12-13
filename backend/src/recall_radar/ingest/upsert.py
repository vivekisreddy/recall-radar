"""Idempotent writes: running the same ingest twice never duplicates a recall."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from itertools import islice

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from recall_radar.core.identifiers import normalize_model, normalize_upc
from recall_radar.models import Recall, RecallProduct, RecallVehicle
from recall_radar.sources.base import NormalizedRecall, ProductRef

# NormalizedRecall fields copied straight onto the Recall row.
_NOT_COLUMNS = {"vehicles", "products", "structured_by"}
_COLUMNS = [f.name for f in fields(NormalizedRecall) if f.name not in _NOT_COLUMNS]

CHUNK = 500  # recalls looked up and committed together


@dataclass
class UpsertResult:
    new: int = 0
    updated: int = 0
    unchanged: int = 0

    def __iadd__(self, other: "UpsertResult") -> "UpsertResult":
        self.new += other.new
        self.updated += other.updated
        self.unchanged += other.unchanged
        return self


def _chunks(items: Iterable[NormalizedRecall], size: int) -> Iterator[list[NormalizedRecall]]:
    it = iter(items)
    while chunk := list(islice(it, size)):
        yield chunk


def _product_row(p: ProductRef) -> RecallProduct:
    return RecallProduct(
        brand=p.brand,
        product_name=p.product_name,
        model_number=p.model_number,
        model_norm=normalize_model(p.model_number),
        upc=normalize_upc(p.upc),
        lot_codes=p.lot_codes,
        date_ranges=p.date_ranges,
    )


def _product_key(brand, name, model) -> tuple:
    return (brand or "", name or "", model or "")


def _stamp(recall: Recall, item: NormalizedRecall) -> None:
    if item.structured_by:
        recall.extracted_at = datetime.now(UTC)
        recall.extraction_model = item.structured_by


def upsert_recalls(db: Session, items: Iterable[NormalizedRecall]) -> UpsertResult:
    total = UpsertResult()
    for chunk in _chunks(items, CHUNK):
        total += _upsert_chunk(db, chunk)
        db.commit()
    return total


def _upsert_chunk(db: Session, chunk: list[NormalizedRecall]) -> UpsertResult:
    result = UpsertResult()
    # One query per source per chunk instead of one per recall: the NHTSA backfill is ~15K.
    existing: dict[tuple, Recall] = {}
    for source in {i.source for i in chunk}:
        ids = [i.source_id for i in chunk if i.source is source]
        rows = db.scalars(
            select(Recall)
            .where(Recall.source == source, Recall.source_id.in_(ids))
            .options(selectinload(Recall.vehicles), selectinload(Recall.products))
        )
        existing.update({(r.source, r.source_id): r for r in rows})

    for item in chunk:
        recall = existing.get((item.source, item.source_id))
        if recall is None:
            recall = Recall(**{name: getattr(item, name) for name in _COLUMNS})
            recall.vehicles = [RecallVehicle(**vars(v)) for v in item.vehicles]
            recall.products = [_product_row(p) for p in item.products]
            _stamp(recall, item)
            db.add(recall)
            existing[(item.source, item.source_id)] = recall  # duplicates within one batch
            result.new += 1
            continue

        changed = False
        for name in _COLUMNS:
            if getattr(recall, name) != getattr(item, name):
                setattr(recall, name, getattr(item, name))
                changed = True
        known_v = {(v.make, v.model, v.model_year) for v in recall.vehicles}
        for v in item.vehicles:
            if (v.make, v.model, v.model_year) not in known_v:
                recall.vehicles.append(RecallVehicle(**vars(v)))
                known_v.add((v.make, v.model, v.model_year))
                changed = True
        known_p = {_product_key(p.brand, p.product_name, p.model_number) for p in recall.products}
        for p in item.products:
            key = _product_key(p.brand, p.product_name, p.model_number)
            if key not in known_p:
                recall.products.append(_product_row(p))
                known_p.add(key)
                changed = True
        if changed:
            # Payload changed: clear the extraction stamp so the pipeline re-extracts it,
            # unless the source itself is structured.
            recall.extracted_at = None
            recall.extraction_model = None
            _stamp(recall, item)
            result.updated += 1
        else:
            result.unchanged += 1
    return result
