"""Write an extraction to recall_products, replacing whatever an earlier run wrote.

RecallProduct holds one model number and one UPC per row (that's what the matcher indexes),
so a product with 3 models and 2 UPCs becomes 5 rows, each carrying the product's brand,
name, lots and date ranges. A product with no identifiers still gets one row: the name is
useful for the embedding search later."""

from datetime import UTC, datetime

from recall_radar.core.identifiers import normalize_model, normalize_upc
from recall_radar.extract.schema import Extraction
from recall_radar.models import Recall, RecallProduct, RecallSource, Severity


def product_rows(extraction: Extraction) -> list[RecallProduct]:
    rows: list[RecallProduct] = []
    for p in extraction.products:
        common = {
            "brand": p.brand,
            "product_name": p.product_name,
            "lot_codes": [lot.model_dump() for lot in p.lot_codes] or None,
            "date_ranges": [d.model_dump() for d in p.date_ranges] or None,
        }
        before = len(rows)
        for m in p.model_numbers:
            if norm := normalize_model(m):
                rows.append(RecallProduct(**common, model_number=m, model_norm=norm))
        for u in p.upcs:
            if upc := normalize_upc(u):
                rows.append(RecallProduct(**common, upc=upc))
        if len(rows) == before:
            rows.append(RecallProduct(**common))
    return rows


def apply_extraction(recall: Recall, extraction: Extraction, extractor_name: str) -> int:
    """Mutates `recall` (caller commits). Returns the number of product rows written."""
    recall.products = product_rows(extraction)
    # CPSC has no severity field of its own; FDA's Class I/II/III is authoritative.
    if recall.source is RecallSource.cpsc and extraction.severity:
        recall.severity = Severity(extraction.severity)
    recall.extracted_at = datetime.now(UTC)
    recall.extraction_model = extractor_name[:64]
    return len(recall.products)
