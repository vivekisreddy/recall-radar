"""NHTSA vehicle recalls. Docs: https://www.nhtsa.gov/nhtsa-datasets-and-apis

Gotchas found in research/api-exploration/notebooks/03_nhtsa.ipynb:
- ReportReceivedDate is DD/MM/YYYY (day first).
- The same campaign comes back under every vehicle it covers, so records are grouped by
  campaign number into one recall with many vehicles.
- There's no "list everything" endpoint: the full backfill (and child car seats) comes from
  the bulk file FLAT_RCL_POST_2010.zip.
"""

import io
import logging
import zipfile
from collections.abc import Iterable
from datetime import date, datetime

import httpx

from recall_radar.models import RecallSource, Severity
from recall_radar.sources.base import NormalizedRecall, VehicleRef, http_client

log = logging.getLogger(__name__)

BY_VEHICLE_URL = "https://api.nhtsa.gov/recalls/recallsByVehicle"
BY_CAMPAIGN_URL = "https://api.nhtsa.gov/recalls/campaignNumber"
BULK_URL = "https://static.nhtsa.gov/odi/ffdd/rcl/FLAT_RCL_POST_2010.zip"

# FLAT_RCL is tab-separated with no header row. Zero-based positions of the columns we use,
# from NHTSA's RCL.txt layout (RECORD_ID, CAMPNO, MAKETXT, MODELTXT, YEARTXT, ...).
_CAMPNO, _MAKE, _MODEL, _YEAR = 1, 2, 3, 4
_COMPONENT, _MANUFACTURER, _TYPE, _RCDATE = 6, 7, 10, 15
_DEFECT, _CONSEQUENCE, _REMEDY, _NOTES = 19, 20, 21, 22
_DO_NOT_DRIVE, _PARK_OUTSIDE = 27, 28
_MIN_COLUMNS = _NOTES + 1  # rows shorter than this are truncated or corrupt

_CATEGORY = {"V": "vehicle", "E": "equipment", "T": "tire", "C": "child_seat"}
_UNKNOWN_YEAR = 9999  # equipment and car seats that aren't tied to a model year

# Some rows carry Windows-1252 punctuation as raw control characters (U+0092 for ’). Map those
# back to the intended character; the few codes Windows-1252 leaves undefined are dropped.
_C1_FIXES = {code: bytes([code]).decode("cp1252", errors="ignore") for code in range(0x80, 0xA0)}


def fetch_by_vehicle(make: str, model: str, year: int, client: httpx.Client | None = None) -> list:
    params = {"make": make, "model": model, "modelYear": year}
    with http_client(client) as c:
        resp = c.get(BY_VEHICLE_URL, params=params)
        resp.raise_for_status()
        return resp.json().get("results", [])


def _component(value: str | None) -> str:
    """'STEERING:HYDRAULIC POWER ASSIST:PUMP' -> 'Steering › Hydraulic power assist › Pump'."""
    return " › ".join(
        part.strip().capitalize() for part in (value or "").split(":") if part.strip()
    )


def _dmy(value: str | None) -> date | None:
    return datetime.strptime(value, "%d/%m/%Y").date() if value else None


def _vehicle(rec: dict) -> VehicleRef | None:
    """None for rows with no real model year (equipment, car seats)."""
    year = str(rec.get("ModelYear") or "").strip()
    if not year.isdigit() or int(year) == _UNKNOWN_YEAR:
        return None
    # Truncate to the column widths so one odd row can't fail the whole bulk load.
    return VehicleRef(
        make=rec["Make"].strip().upper()[:64],
        model=rec["Model"].strip().upper()[:128],
        model_year=int(year),
    )


def normalize_many(records: list[dict]) -> list[NormalizedRecall]:
    """Group raw rows by campaign number: one recall, many vehicles."""
    by_campaign: dict[str, NormalizedRecall] = {}
    for rec in records:
        campaign = rec["NHTSACampaignNumber"]
        vehicle = _vehicle(rec)
        if campaign in by_campaign:
            existing = by_campaign[campaign]
            if vehicle and vehicle not in existing.vehicles:
                existing.vehicles.append(vehicle)
            continue
        critical = rec.get("parkIt") or rec.get("parkOutSide")
        by_campaign[campaign] = NormalizedRecall(
            source=RecallSource.nhtsa,
            source_id=campaign,
            title=f"{rec.get('Manufacturer', '').strip()}: {_component(rec.get('Component'))}",
            raw=rec,
            hazard=rec.get("Consequence"),
            remedy=rec.get("Remedy"),
            category=_CATEGORY.get(rec.get("RecallTypeCode", "V"), "vehicle"),
            severity=Severity.critical if critical else None,
            recall_date=_dmy(rec.get("ReportReceivedDate")),
            vehicles=[vehicle] if vehicle else [],
        )
    return list(by_campaign.values())


def download_bulk(client: httpx.Client | None = None) -> bytes:
    with http_client(client) as c:
        resp = c.get(BULK_URL)
        resp.raise_for_status()
        return resp.content


def _ymd(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None


def _flag(value: str) -> bool:
    return value.strip().upper() in ("Y", "YES", "TRUE", "1")


def parse_flat_file(
    lines: Iterable[str], start: date | None = None, end: date | None = None
) -> list[dict]:
    """Turn FLAT_RCL rows into the same dicts the recalls API returns, so normalize_many can
    group them. Rows received outside [start, end] are dropped; rows with no date are kept."""
    records = []
    skipped = 0
    for line in lines:
        cols = line.rstrip("\r\n").split("\t")
        if len(cols) < _MIN_COLUMNS or not cols[_CAMPNO].strip():
            skipped += 1
            continue
        cols += [""] * (_PARK_OUTSIDE + 1 - len(cols))  # older layouts lack the last columns
        received = _ymd(cols[_RCDATE].strip())
        if received and ((start and received < start) or (end and received > end)):
            continue
        records.append(
            {
                "Manufacturer": cols[_MANUFACTURER].strip(),
                "NHTSACampaignNumber": cols[_CAMPNO].strip(),
                "parkIt": _flag(cols[_DO_NOT_DRIVE]),
                "parkOutSide": _flag(cols[_PARK_OUTSIDE]),
                "ReportReceivedDate": received.strftime("%d/%m/%Y") if received else None,
                "Component": cols[_COMPONENT].strip(),
                "Summary": cols[_DEFECT].strip() or None,
                "Consequence": cols[_CONSEQUENCE].strip() or None,
                "Remedy": cols[_REMEDY].strip() or None,
                "Notes": cols[_NOTES].strip() or None,
                "ModelYear": cols[_YEAR].strip(),
                "Make": cols[_MAKE].strip(),
                "Model": cols[_MODEL].strip(),
                "RecallTypeCode": cols[_TYPE].strip().upper(),
            }
        )
    if skipped:
        log.warning("skipped malformed NHTSA bulk rows", extra={"skipped": skipped})
    return records


def parse_bulk_zip(data: bytes, start: date | None = None, end: date | None = None) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        name = next(n for n in archive.namelist() if n.lower().endswith(".txt"))
        with archive.open(name) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="\n")
            return parse_flat_file((line.translate(_C1_FIXES) for line in text), start, end)


def fetch_bulk(start: date, end: date, client: httpx.Client | None = None) -> list[dict]:
    return parse_bulk_zip(download_bulk(client), start, end)
