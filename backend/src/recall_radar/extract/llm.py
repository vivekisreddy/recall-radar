"""Claude as the extractor, with structured outputs so every response parses into `Extraction`.

Docs: https://platform.claude.com/docs/en/build-with-claude/structured-outputs
      https://platform.claude.com/docs/en/build-with-claude/batch-processing

Two ways to run:
  ClaudeExtractor.extract(text)       one request, answer now (daily trickle, the eval)
  submit_batch / collect_batch        Message Batches: half price, results within 24h
                                      (the one-off backfill of tens of thousands of notices)
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from recall_radar.extract.schema import Extraction

SYSTEM_PROMPT = """\
You extract product identifiers from US government recall notices (CPSC consumer products and \
FDA food, drug and device enforcement reports). A consumer will later photograph a product label \
and we match it against what you extract, so precision matters more than recall.

Rules:
- Copy identifiers EXACTLY as they appear in the notice (same characters, same punctuation). \
Never invent, complete, reformat or guess an identifier. If unsure, leave it out.
- model_numbers: model, item, style, SKU, part, catalog or REF numbers that identify the product. \
Not phone numbers, not recall numbers, not dates, not sizes, not quantities, not regulation numbers.
- upcs: UPC/GTIN/EAN barcode numbers only.
- lot_codes: lot, batch or serial codes, with the expiration/best-by date for that lot if stated.
- date_ranges: when the products were manufactured or sold, or best-by/expiration windows that \
apply to the whole product rather than one lot.
- One product per distinct item (different names, flavors or sizes sold as separate products). \
Put each identifier on the product it belongs to.
- brand is the brand on the product, not the retailer or importer.
- Return an empty products list if the notice identifies no product.
"""

DEFAULT_MAX_TOKENS = 4096


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def __iadd__(self, other: "Usage") -> "Usage":
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_input_tokens += other.cache_read_input_tokens
        self.cache_creation_input_tokens += other.cache_creation_input_tokens
        return self

    @classmethod
    def from_api(cls, usage: Any) -> "Usage":
        return cls(
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        )


class Extractor(Protocol):
    name: str

    def extract(self, text: str) -> tuple[Extraction, Usage]: ...


def _messages(text: str) -> list[dict]:
    return [{"role": "user", "content": f"<notice>\n{text}\n</notice>"}]


def _system() -> list[dict]:
    # Same prefix on every call: cacheable once it's long enough for the model's cache minimum.
    return [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]


class ClaudeExtractor:
    def __init__(self, model: str, api_key: str | None = None, client: Any = None):
        if client is None:
            import anthropic  # imported lazily: tests and the regex path never need it

            client = anthropic.Anthropic(api_key=api_key)
        self.client = client
        self.model = model
        self.name = model

    def extract(self, text: str) -> tuple[Extraction, Usage]:
        resp = self.client.messages.parse(
            model=self.model,
            max_tokens=DEFAULT_MAX_TOKENS,
            system=_system(),
            messages=_messages(text),
            output_format=Extraction,
        )
        if resp.stop_reason == "max_tokens":
            raise ValueError("extraction cut off at max_tokens")
        return resp.parsed_output, Usage.from_api(resp.usage)


# ---- Message Batches -------------------------------------------------------------------


def batch_requests(model: str, items: Iterable[tuple[str, str]]) -> list[dict]:
    """(custom_id, text) pairs -> batch request bodies with the same JSON schema as .parse()."""
    from anthropic import transform_schema

    schema = transform_schema(Extraction)
    return [
        {
            "custom_id": custom_id,
            "params": {
                "model": model,
                "max_tokens": DEFAULT_MAX_TOKENS,
                "system": _system(),
                "messages": _messages(text),
                "output_config": {"format": {"type": "json_schema", "schema": schema}},
            },
        }
        for custom_id, text in items
    ]


@dataclass
class BatchResult:
    custom_id: str
    extraction: Extraction | None
    usage: Usage
    error: str | None = None


def parse_batch_results(results: Iterable[Any]) -> Iterator[BatchResult]:
    for r in results:
        if r.result.type != "succeeded":
            yield BatchResult(r.custom_id, None, Usage(), error=r.result.type)
            continue
        msg = r.result.message
        usage = Usage.from_api(msg.usage)
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            yield BatchResult(r.custom_id, Extraction.model_validate_json(text), usage)
        except ValueError as exc:
            yield BatchResult(r.custom_id, None, usage, error=f"invalid json: {exc}"[:300])
