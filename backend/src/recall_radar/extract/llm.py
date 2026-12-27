"""Call Claude with the extraction schema as a forced tool, so the reply is always JSON."""

import httpx

from recall_radar.extract.schema import Extraction, tool_input_schema
from recall_radar.sources.base import http_client

URL = "https://api.anthropic.com/v1/messages"
TOOL = "record_recalled_products"

SYSTEM = """You read a US government product recall notice and list every recalled product in it.

Rules:
- Copy identifiers exactly as written. Never invent or complete a model number, UPC or lot.
- One entry per distinct model/UPC. If the text pairs several models with several UPCs or date
  ranges (a table flattened into prose), keep each pairing together.
- Leave a field null or empty when the text does not state it. Many recalls name no identifier
  at all; return one entry with only brand and product_name in that case.
- Dates are YYYY-MM-DD. Skip dates you cannot place precisely.
- Ignore retailer, distributor and contact details."""


def extract_products(
    text: str, *, api_key: str, model: str, client: httpx.Client | None = None
) -> Extraction:
    body = {
        "model": model,
        "max_tokens": 4096,
        "system": SYSTEM,
        "tools": [
            {
                "name": TOOL,
                "description": "Record the recalled products found in the notice.",
                "input_schema": tool_input_schema(),
            }
        ],
        "tool_choice": {"type": "tool", "name": TOOL},
        "messages": [{"role": "user", "content": text}],
    }
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    with http_client(client) as c:
        resp = c.post(URL, json=body, headers=headers)
        resp.raise_for_status()
        blocks = resp.json()["content"]
    tool_use = next(b for b in blocks if b["type"] == "tool_use")
    return Extraction.model_validate(tool_use["input"])
