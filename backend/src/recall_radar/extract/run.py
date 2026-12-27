"""Turn a recall's free text into `recall_products` rows. Re-running replaces the old rows."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from recall_radar.config import get_settings
from recall_radar.core.identifiers import normalize_model, normalize_upc
from recall_radar.extract import llm
from recall_radar.extract.schema import Extraction
from recall_radar.models import Recall, RecallProduct, RecallSource

log = logging.getLogger(__name__)

Extractor = Callable[[str], Extraction]

# NHTSA vehicles are already structured in recall_vehicles; its text isn't about products.
EXTRACTED_SOURCES = (RecallSource.cpsc, RecallSource.fda)


def recall_text(recall: Recall) -> str:
    """The prose an extractor should read, pulled from the original agency payload."""
    raw = recall.raw
    parts = [f"Title: {recall.title}"]
    if recall.source is RecallSource.cpsc:
        parts.append(f"Description: {raw.get('Description') or ''}")
        for product in raw.get("Products") or []:
            parts.append(f"Product: {product.get('Name') or ''} {product.get('Model') or ''}")
        for upc in raw.get("ProductUPCs") or []:
            parts.append(f"UPC: {upc.get('UPC') if isinstance(upc, dict) else upc}")
    else:
        brand = (raw.get("openfda") or {}).get("brand_name") or []
        parts += [
            f"Recalling firm: {raw.get('recalling_firm') or ''}",
            f"Brand: {', '.join(brand)}",
            f"Product: {raw.get('product_description') or ''}",
            f"Codes: {raw.get('code_info') or ''}",
            f"Reason: {raw.get('reason_for_recall') or ''}",
        ]
    return "\n".join(parts)


def default_extractor() -> Extractor:
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set; extraction needs it")
    return lambda text: llm.extract_products(
        text, api_key=settings.anthropic_api_key, model=settings.extraction_model
    )


def extract_recall(db: Session, recall: Recall, extractor: Extractor, model_name: str) -> int:
    """Replace the recall's products with a fresh extraction and stamp it. Returns product count."""
    extraction = extractor(recall_text(recall))
    recall.products = [
        RecallProduct(
            brand=p.brand,
            product_name=p.product_name,
            model_number=p.model_number,
            model_norm=normalize_model(p.model_number),
            upc=normalize_upc(p.upc),
            ndc=p.ndc,
            udi=p.udi,
            lot_codes=[lot.model_dump() for lot in p.lot_codes] or None,
            date_ranges=[r.model_dump(by_alias=True) for r in p.date_ranges] or None,
        )
        for p in extraction.products
    ]
    recall.extracted_at = datetime.now(UTC)
    recall.extraction_model = model_name
    db.commit()
    return len(recall.products)


def extract_pending(
    db: Session, limit: int = 50, extractor: Extractor | None = None
) -> tuple[int, int]:
    """Extract up to `limit` recalls that have never been extracted, or changed since.

    Returns (extracted, failed). One bad recall is logged and skipped, not fatal.
    """
    extractor = extractor or default_extractor()
    model_name = get_settings().extraction_model
    pending = db.scalars(
        select(Recall)
        .where(Recall.extracted_at.is_(None), Recall.source.in_(EXTRACTED_SOURCES))
        .order_by(Recall.recall_date.desc().nulls_last())
        .limit(limit)
    ).all()
    done = failed = 0
    for recall in pending:
        try:
            extract_recall(db, recall, extractor, model_name)
            done += 1
        except Exception:
            db.rollback()
            failed += 1
            log.exception("extraction failed", extra={"recall_id": str(recall.id)})
    return done, failed
