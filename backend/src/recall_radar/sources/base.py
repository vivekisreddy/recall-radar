"""The common shape every agency payload is mapped into before it touches the database."""

import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import date, datetime

import httpx

from recall_radar.models import RecallSource, Severity

USER_AGENT = "RecallRadar/0.1 (+https://github.com/vivekisreddy/recall-radar)"


def http_client(client: httpx.Client | None = None) -> AbstractContextManager[httpx.Client]:
    """Use the caller's client (tests, connection reuse) without closing it, or make a new one."""
    if client is not None:
        return nullcontext(client)
    return httpx.Client(timeout=60, headers={"User-Agent": USER_AGENT})


RETRY_STATUSES = {429, 500, 502, 503, 504}


def get_with_retry(
    client: httpx.Client,
    url: str,
    params: dict | None = None,
    *,
    attempts: int = 5,
    sleep: Callable[[float], None] | None = None,
) -> httpx.Response:
    """GET with exponential backoff on rate limits, 5xx and dropped connections.
    A multi-year backfill makes hundreds of calls; one hiccup shouldn't lose a whole window."""
    sleep = sleep or time.sleep
    for attempt in range(attempts):
        try:
            resp = client.get(url, params=params)
        except httpx.TransportError:
            if attempt == attempts - 1:
                raise
        else:
            if resp.status_code not in RETRY_STATUSES or attempt == attempts - 1:
                return resp
            retry_after = resp.headers.get("Retry-After", "")
            if retry_after.isdigit():
                sleep(min(int(retry_after), 120))
                continue
        sleep(min(2**attempt, 60))
    raise AssertionError("unreachable")


@dataclass
class VehicleRef:
    make: str
    model: str
    model_year: int


@dataclass
class ProductRef:
    """A product the agency itself lists in structured form (NHTSA tires, car seats, equipment).
    CPSC and FDA bury products in free text, so theirs come from the extraction step instead."""

    brand: str | None = None
    product_name: str | None = None
    model_number: str | None = None
    upc: str | None = None
    lot_codes: list[dict] | None = None
    date_ranges: list[dict] | None = None


@dataclass
class NormalizedRecall:
    source: RecallSource
    source_id: str
    title: str
    raw: dict
    event_id: str | None = None
    hazard: str | None = None
    remedy: str | None = None
    category: str | None = None
    severity: Severity | None = None
    recall_date: date | None = None
    source_updated_at: datetime | None = None
    url: str | None = None
    image_url: str | None = None
    vehicles: list[VehicleRef] = field(default_factory=list)
    products: list[ProductRef] = field(default_factory=list)
    # Set when the source is already structured (NHTSA): the recall needs no LLM extraction.
    structured_by: str | None = None


def shorten(text: str | None, limit: int = 140) -> str:
    """Cut long agency text at a word boundary for use as a title."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
