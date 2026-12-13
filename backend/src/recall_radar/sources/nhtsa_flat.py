"""NHTSA's bulk recall file: every vehicle, tire, child seat and equipment recall since 2010.

Download: https://static.nhtsa.gov/odi/ffdd/rcl/FLAT_RCL_POST_2010.zip
Dictionary: https://static.nhtsa.gov/odi/ffdd/rcl/RCL.txt

One tab-separated row per (campaign, make, model, year), no header row, dates YYYYMMDD,
year 9999 when it doesn't apply (equipment, seats, tires). Fields 1-24 have been stable for
years; NHTSA has appended fields since (manufacturer component details, "do not drive" and
"park outside" flags), so fields past 24 are read only if present.

If NHTSA ever changes the layout, `check_layout` fails loudly instead of loading garbage.
Compare COLUMNS with RCL.txt and run `recall-radar backfill nhtsa --file X --inspect`.
"""

import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from pathlib import Path

import httpx

from recall_radar.models import RecallSource, Severity
from recall_radar.sources.base import (
    NormalizedRecall,
    ProductRef,
    VehicleRef,
    http_client,
)
from recall_radar.sources.nhtsa import _component

URL = "https://static.nhtsa.gov/odi/ffdd/rcl/FLAT_RCL_POST_2010.zip"
STRUCTURED_BY = "source:nhtsa-flat"

COLUMNS = [
    "RECORD_ID", "CAMPNO", "MAKETXT", "MODELTXT", "YEARTXT", "MFGCAMPNO", "COMPNAME",
    "MFGNAME", "BGMAN", "ENDMAN", "RCLTYPECD", "POTAFF", "ODATE", "INFLUENCED_BY", "MFGTXT",
    "RCDATE", "DATEA", "RPNO", "FMVSS", "DESC_DEFECT", "CONEQUENCE_DEFECT",
    "CORRECTIVE_ACTION", "NOTES", "RCL_CMPT_ID",
    # Appended later; present in newer files only.
    "MFR_COMP_NAME", "MFR_COMP_DESC", "MFR_COMP_PTNO", "DO_NOT_DRIVE", "PARK_OUTSIDE",
]  # fmt: skip
REQUIRED = 24

# Columns that differ per row of one campaign; everything else describes the campaign.
_PER_ROW = {"RECORD_ID", "MAKETXT", "MODELTXT", "YEARTXT", "RCL_CMPT_ID", "COMPNAME",
            "MFR_COMP_NAME", "MFR_COMP_DESC", "MFR_COMP_PTNO"}  # fmt: skip

CATEGORY = {"V": "vehicle", "T": "tire", "C": "child_seat", "E": "equipment"}
_CAMPNO = re.compile(r"^\d{2}[VETC]\d{6}$")
_YES = {"Y", "YES", "TRUE", "1"}


class LayoutError(ValueError):
    pass


def download(dest: Path, client: httpx.Client | None = None) -> Path:
    with http_client(client) as c, c.stream("GET", URL, timeout=300) as resp:
        resp.raise_for_status()
        with dest.open("wb") as f:
            for block in resp.iter_bytes():
                f.write(block)
    return dest


def _lines(path: Path) -> Iterator[str]:
    """Lines of the .txt, read straight out of the .zip if given one. The file is Windows-1252."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            name = next(n for n in zf.namelist() if n.lower().endswith(".txt"))
            with zf.open(name) as raw:
                yield from io.TextIOWrapper(raw, encoding="cp1252", errors="replace")
    else:
        with path.open(encoding="cp1252", errors="replace") as f:
            yield from f


def parse_line(line: str) -> dict[str, str] | None:
    values = line.rstrip("\r\n").split("\t")
    if len(values) < REQUIRED:
        return None
    return {name: value.strip() for name, value in zip(COLUMNS, values, strict=False)}


def rows(path: Path) -> Iterator[dict[str, str]]:
    for line in _lines(path):
        if line.strip() and (row := parse_line(line)) is not None:
            yield row


def check_layout(sample: list[dict[str, str]]) -> None:
    """Fail loudly if the columns don't look like RCL.txt says they should."""
    if not sample:
        raise LayoutError("no rows with 24+ tab-separated fields: is this FLAT_RCL?")
    bad = [r for r in sample if not _CAMPNO.match(r["CAMPNO"]) or not r["YEARTXT"].isdigit()]
    if len(bad) > len(sample) // 10:
        raise LayoutError(
            f"{len(bad)}/{len(sample)} rows don't have a campaign number in field 2 and a year in "
            f"field 5 (first bad row: {bad[0]['CAMPNO']!r}, {bad[0]['YEARTXT']!r}). "
            "Compare sources/nhtsa_flat.py COLUMNS with RCL.txt."
        )


def _ymd(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y%m%d").date() if value else None
    except ValueError:
        return None


def _iso(value: str) -> str | None:
    d = _ymd(value)
    return d.isoformat() if d else None


def _is_yes(value: str | None) -> bool:
    return (value or "").strip().upper() in _YES


def _campaign(first: dict[str, str], group: list[dict[str, str]]) -> NormalizedRecall:
    kind = first["RCLTYPECD"][:1].upper()
    vehicles: list[VehicleRef] = []
    products: list[ProductRef] = []
    components: list[str] = []
    for r in group:
        make, model = r["MAKETXT"].upper(), r["MODELTXT"].upper()
        year = int(r["YEARTXT"]) if r["YEARTXT"].isdigit() else 9999
        if r["COMPNAME"] and r["COMPNAME"] not in components:
            components.append(r["COMPNAME"])
        if kind == "V" and year != 9999 and make and model:
            ref = VehicleRef(make=make, model=model, model_year=year)
            if ref not in vehicles:
                vehicles.append(ref)
        elif kind != "V" and (make or model):
            ref = ProductRef(
                brand=r["MAKETXT"] or None,
                product_name=r["MODELTXT"] or None,
                model_number=r["MODELTXT"] or None,
                date_ranges=[
                    {"kind": "manufactured", "start": _iso(r["BGMAN"]), "end": _iso(r["ENDMAN"])}
                ]
                if (r["BGMAN"] or r["ENDMAN"])
                else None,
            )
            if all((p.brand, p.model_number) != (ref.brand, ref.model_number) for p in products):
                products.append(ref)

    critical = _is_yes(first.get("DO_NOT_DRIVE")) or _is_yes(first.get("PARK_OUTSIDE"))
    raw = {k: v for k, v in first.items() if k not in _PER_ROW}
    raw["COMPONENTS"] = components
    raw["ROWS"] = len(group)
    return NormalizedRecall(
        source=RecallSource.nhtsa,
        source_id=first["CAMPNO"],
        event_id=first["MFGCAMPNO"] or None,
        title=f"{first['MFGNAME']}: {_component(components[0] if components else '')}".strip(),
        raw=raw,
        hazard=first["CONEQUENCE_DEFECT"] or first["DESC_DEFECT"] or None,
        remedy=first["CORRECTIVE_ACTION"] or None,
        category=CATEGORY.get(kind, "vehicle"),
        severity=Severity.critical if critical else None,
        recall_date=_ymd(first["RCDATE"]),
        url=f"https://www.nhtsa.gov/recalls?nhtsaId={first['CAMPNO']}",
        vehicles=vehicles,
        products=products,
        structured_by=STRUCTURED_BY,
    )


def normalize_rows(
    all_rows: Iterable[dict[str, str]], since: date | None = None
) -> list[NormalizedRecall]:
    """Group rows by campaign. With `since`, keep campaigns received or changed on/after it
    (RCDATE or DATEA), so a daily run also picks up vehicles added to old campaigns."""
    groups: dict[str, list[dict[str, str]]] = {}
    sample: list[dict[str, str]] = []
    for r in all_rows:
        if len(sample) < 200:
            sample.append(r)
            if len(sample) == 200:
                check_layout(sample)
        groups.setdefault(r["CAMPNO"], []).append(r)
    if len(sample) < 200:
        check_layout(sample)

    out = []
    for campno, group in groups.items():
        if not _CAMPNO.match(campno):
            continue
        group.sort(key=lambda r: int(r["RECORD_ID"]) if r["RECORD_ID"].isdigit() else 0)
        if since is not None:
            newest = max(
                (d for r in group for d in (_ymd(r["RCDATE"]), _ymd(r["DATEA"])) if d),
                default=None,
            )
            if newest is None or newest < since:
                continue
        out.append(_campaign(group[0], group))
    return out


def load(path: Path, since: date | None = None) -> tuple[int, list[NormalizedRecall]]:
    """(rows read, campaigns) from a FLAT_RCL .zip or .txt."""
    counted = 0

    def counting() -> Iterator[dict[str, str]]:
        nonlocal counted
        for r in rows(path):
            counted += 1
            yield r

    items = normalize_rows(counting(), since)
    return counted, items
