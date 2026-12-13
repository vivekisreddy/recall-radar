"""How good is extraction? Precision / recall / F1 per identifier type on the golden set.

Identifiers are compared after the same normalization the matcher uses (models and lots:
uppercase alphanumerics; UPCs: digits only), so "MMT-8062" == "mmt 8062". Scoring is over
sets per notice, micro-averaged: every identifier counts once.

    uv run recall-radar eval --extractor regex
    uv run recall-radar eval --extractor claude        # needs ANTHROPIC_API_KEY in .env
"""

import json
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from recall_radar.core.identifiers import normalize_model
from recall_radar.extract.grounding import ground
from recall_radar.extract.llm import Extractor, Usage
from recall_radar.extract.schema import Extraction
from recall_radar.extract.text import source_text
from recall_radar.models import RecallSource

GOLDEN = Path(__file__).resolve().parents[3] / "evals/golden/extraction-v1.jsonl"
KINDS = ("models", "upcs", "lots")


def _norm_upc(value: str) -> str | None:
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits or None


NORMALIZERS: dict[str, Callable[[str], str | None]] = {
    "models": normalize_model,
    "upcs": _norm_upc,
    "lots": normalize_model,
}


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    def add(self, other: "Counts") -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    def as_dict(self) -> dict:
        return {
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "precision": round(self.precision, 3),
            "recall": round(self.recall, 3),
            "f1": round(self.f1, 3),
        }


@dataclass
class ItemResult:
    id: str
    source: str
    counts: dict[str, Counts]
    missed: dict[str, list[str]]
    extra: dict[str, list[str]]
    latency_ms: float
    dropped: int
    error: str | None = None


@dataclass
class Report:
    extractor: str
    items: list[ItemResult] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)

    def totals(self, source: str | None = None) -> dict[str, Counts]:
        out = {k: Counts() for k in (*KINDS, "all")}
        for item in self.items:
            if source and item.source != source:
                continue
            for k in KINDS:
                out[k].add(item.counts[k])
                out["all"].add(item.counts[k])
        return out

    @property
    def exact_match_rate(self) -> float:
        ok = sum(1 for i in self.items if all(c.fp == c.fn == 0 for c in i.counts.values()))
        return ok / len(self.items) if self.items else 0.0

    @property
    def p95_latency_ms(self) -> float:
        lat = sorted(i.latency_ms for i in self.items)
        if len(lat) < 2:
            return lat[0] if lat else 0.0
        return statistics.quantiles(lat, n=20)[-1]

    def as_dict(self) -> dict:
        return {
            "extractor": self.extractor,
            "notices": len(self.items),
            "errors": sum(1 for i in self.items if i.error),
            "exact_match_rate": round(self.exact_match_rate, 3),
            "p95_latency_ms": round(self.p95_latency_ms, 1),
            "usage": vars(self.usage),
            "overall": {k: c.as_dict() for k, c in self.totals().items()},
            "by_source": {
                s: {k: c.as_dict() for k, c in self.totals(s).items()} for s in ("cpsc", "fda")
            },
            "items": [
                {
                    "id": i.id,
                    "missed": i.missed,
                    "extra": i.extra,
                    "dropped_by_grounding": i.dropped,
                    "error": i.error,
                }
                for i in self.items
                if i.error or any(i.missed.values()) or any(i.extra.values())
            ],
        }


def load_golden(path: Path = GOLDEN) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def identifiers(extraction: Extraction) -> dict[str, list[str]]:
    return {
        "models": [m for p in extraction.products for m in p.model_numbers],
        "upcs": [u for p in extraction.products for u in p.upcs],
        "lots": [lot.lot for p in extraction.products for lot in p.lot_codes],
    }


def score(predicted: dict[str, list[str]], expected: dict[str, list[str]]):
    counts, missed, extra = {}, {}, {}
    for k in KINDS:
        norm = NORMALIZERS[k]
        pred = {n for v in predicted.get(k, []) if (n := norm(v))}
        gold = {n for v in expected.get(k, []) if (n := norm(v))}
        counts[k] = Counts(tp=len(pred & gold), fp=len(pred - gold), fn=len(gold - pred))
        missed[k] = sorted(gold - pred)
        extra[k] = sorted(pred - gold)
    return counts, missed, extra


def run(extractor: Extractor, golden: list[dict] | None = None) -> Report:
    report = Report(extractor=extractor.name)
    for row in golden if golden is not None else load_golden():
        source = RecallSource(row["source"])
        text = source_text(source, row["raw"])
        expected = {k: row[k] for k in KINDS}
        started = time.perf_counter()
        error = None
        dropped = 0
        try:
            extraction, usage = extractor.extract(text)
            report.usage += usage
            extraction, d = ground(extraction, text)
            dropped = d.total
        except Exception as exc:
            extraction, error = Extraction(products=[]), f"{type(exc).__name__}: {exc}"[:300]
        latency = (time.perf_counter() - started) * 1000
        counts, missed, extra = score(identifiers(extraction), expected)
        report.items.append(
            ItemResult(row["id"], row["source"], counts, missed, extra, latency, dropped, error)
        )
    return report


def format_report(report: Report) -> str:
    lines = [f"extractor: {report.extractor}   notices: {len(report.items)}"]
    lines.append(f"{'':10}{'precision':>10}{'recall':>8}{'f1':>7}   tp/fp/fn")
    for scope, totals in [("overall", report.totals())] + [
        (s, report.totals(s)) for s in ("cpsc", "fda")
    ]:
        lines.append(f"-- {scope}")
        for k, c in totals.items():
            lines.append(
                f"{k:10}{c.precision:>10.3f}{c.recall:>8.3f}{c.f1:>7.3f}   {c.tp}/{c.fp}/{c.fn}"
            )
    lines.append(f"exact-match notices: {report.exact_match_rate:.1%}")
    lines.append(f"p95 latency: {report.p95_latency_ms:.0f} ms")
    u = report.usage
    if u.input_tokens:
        lines.append(f"tokens: {u.input_tokens} in, {u.output_tokens} out")
    return "\n".join(lines)
