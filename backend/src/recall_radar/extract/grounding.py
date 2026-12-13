"""Hallucination guard: an identifier survives only if it literally appears in the source.

A made-up model number is worse than a missing one: it would match a user's product to a
recall it isn't part of. So every model number, UPC and lot code is checked against the text
the model was given, after the same normalization the matcher uses."""

import re
from dataclasses import dataclass, field

from recall_radar.core.identifiers import normalize_model
from recall_radar.extract.schema import Extraction

_DIGIT_RUN = re.compile(r"\d[\d \-]{6,}\d")


@dataclass
class Dropped:
    model_numbers: list[str] = field(default_factory=list)
    upcs: list[str] = field(default_factory=list)
    lots: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.model_numbers) + len(self.upcs) + len(self.lots)


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def ground(extraction: Extraction, text: str) -> tuple[Extraction, Dropped]:
    norm_text = normalize_model(text) or ""
    digit_runs = {_digits(m) for m in _DIGIT_RUN.findall(text)}
    dropped = Dropped()

    def in_text(value: str) -> bool:
        n = normalize_model(value)
        return bool(n) and n in norm_text

    def upc_in_text(value: str) -> bool:
        d = _digits(value)
        # Must be (part of) one barcode-like digit run, not digits glued across the text.
        return len(d) >= 8 and any(d in run for run in digit_runs)

    clean = extraction.model_copy(deep=True)
    for p in clean.products:
        keep = [m for m in p.model_numbers if in_text(m)]
        dropped.model_numbers += [m for m in p.model_numbers if m not in keep]
        p.model_numbers = keep

        keep = [u for u in p.upcs if upc_in_text(u)]
        dropped.upcs += [u for u in p.upcs if u not in keep]
        p.upcs = keep

        keep_lots = [lot for lot in p.lot_codes if in_text(lot.lot)]
        dropped.lots += [lot.lot for lot in p.lot_codes if lot not in keep_lots]
        p.lot_codes = keep_lots
    return clean, dropped
