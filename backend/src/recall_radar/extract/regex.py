"""Deterministic baseline: label-driven regexes ("UPC:", "Model No.", "Lot"), no AI.

Two jobs: the bar the LLM has to beat in the eval, and a free first pass over the ~100K FDA
records, which follow a fairly regular "UPC: ... Lot: ..." style."""

import re

from recall_radar.extract.schema import ExtractedProduct, Extraction, LotCode

NAME = "regex-v1"

_TOKEN = r"[A-Z0-9][A-Z0-9\-./]*[A-Z0-9]|[A-Z0-9]"

_UPC = re.compile(
    r"\b(?:UPC|GTIN|EAN|barcode)s?(?:\s*(?:code|number|no\.?|#))?s?\s*[:#]?\s*"
    r"((?:\d[\d \-]{6,17}\d)(?:\s*(?:,|and|&|;)\s*\d[\d \-]{6,17}\d)*)",
    re.IGNORECASE,
)
_MODEL = re.compile(
    r"(?<![/\w])(?:model|item|style|SKU|part|catalog|cat\.|ref\.?)"
    r"(?:\s*(?:numbers?|nos?\.?|#))?\s*[:#]?\s*"
    rf"((?:{_TOKEN})(?:\s*(?:,|and|&|;)\s*(?:{_TOKEN}))*)",
    re.IGNORECASE,
)
_LOT = re.compile(
    r"\b(?:lot|batch|serial)(?:\s*/\s*(?:ref|batch|lot)\b)?"
    r"(?:\s*(?:codes?|numbers?|nos?\.?|#))?s?\s*[:#]?\s*"
    rf"((?:{_TOKEN})(?:\s*(?:,|and|&|;)\s*(?:{_TOKEN}))*)",
    re.IGNORECASE,
)
_SPLIT = re.compile(r"\s*(?:,|\band\b|&|;)\s*", re.IGNORECASE)
# Words the label regexes catch that are never identifiers.
_STOP = {"NUMBER", "NUMBERS", "NO", "AND", "THE", "IS", "ARE", "OF", "ON", "IN", "CODE", "CODES",
         "INCLUDED", "LOCATED", "PRINTED", "FOUND", "LISTED", "BELOW", "ABOVE", "N/A", "NA",
         "ALL", "UNIT", "UNITS", "LABEL", "INFORMATION"}  # fmt: skip


def _items(matches: list[str], *, need_digit: bool) -> list[str]:
    out: list[str] = []
    for m in matches:
        for part in _SPLIT.split(m):
            part = part.strip(" .,;:")
            if not part or part.upper() in _STOP or len(part) < 2:
                continue
            if need_digit and not re.search(r"\d", part):
                continue
            if part not in out:
                out.append(part)
    return out


def extract(text: str, product_name: str = "") -> Extraction:
    upcs = [
        u for u in _items(_UPC.findall(text), need_digit=True) if len(re.sub(r"\D", "", u)) >= 8
    ]
    models = _items(_MODEL.findall(text), need_digit=True)
    lots = _items(_LOT.findall(text), need_digit=True)
    if not (upcs or models or lots):
        return Extraction(products=[])
    return Extraction(
        products=[
            ExtractedProduct(
                product_name=product_name or "unknown",
                model_numbers=models,
                upcs=upcs,
                lot_codes=[LotCode(lot=lot) for lot in lots],
            )
        ]
    )
