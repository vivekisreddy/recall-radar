"""Counts for the Structuring gate: is the database full and structured enough to build on?"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from recall_radar.models import Recall, RecallProduct, RecallSource, RecallVehicle

GATE_STRUCTURED = 20_000


@dataclass
class SourceStats:
    source: str
    recalls: int
    structured: int
    with_identifiers: int  # at least one model number or UPC to match on
    products: int
    vehicles: int


def collect(db: Session) -> list[SourceStats]:
    out = []
    for source in RecallSource:
        base = select(func.count()).select_from(Recall).where(Recall.source == source)
        with_ids = (
            select(func.count(func.distinct(RecallProduct.recall_id)))
            .join(Recall, Recall.id == RecallProduct.recall_id)
            .where(
                Recall.source == source,
                (RecallProduct.model_norm.is_not(None)) | (RecallProduct.upc.is_not(None)),
            )
        )
        out.append(
            SourceStats(
                source=source.value,
                recalls=db.scalar(base),
                structured=db.scalar(base.where(Recall.extracted_at.is_not(None))),
                with_identifiers=db.scalar(with_ids)
                + (
                    db.scalar(
                        select(func.count(func.distinct(RecallVehicle.recall_id)))
                        .join(Recall, Recall.id == RecallVehicle.recall_id)
                        .where(Recall.source == source)
                    )
                    if source is RecallSource.nhtsa
                    else 0
                ),
                products=db.scalar(
                    select(func.count())
                    .select_from(RecallProduct)
                    .join(Recall, Recall.id == RecallProduct.recall_id)
                    .where(Recall.source == source)
                ),
                vehicles=db.scalar(
                    select(func.count())
                    .select_from(RecallVehicle)
                    .join(Recall, Recall.id == RecallVehicle.recall_id)
                    .where(Recall.source == source)
                ),
            )
        )
    return out


def format_stats(rows: list[SourceStats]) -> str:
    lines = [
        f"{'source':8}{'recalls':>10}{'structured':>12}{'matchable':>11}{'products':>10}"
        f"{'vehicles':>10}"
    ]
    for r in rows:
        lines.append(
            f"{r.source:8}{r.recalls:>10,}{r.structured:>12,}{r.with_identifiers:>11,}"
            f"{r.products:>10,}{r.vehicles:>10,}"
        )
    total = sum(r.structured for r in rows)
    verdict = "PASS" if total >= GATE_STRUCTURED else "not yet"
    lines.append(f"\nstructured recalls: {total:,} / {GATE_STRUCTURED:,} gate -> {verdict}")
    lines.append("matchable = has a model number or UPC (products) or a make/model/year (vehicles)")
    return "\n".join(lines)
