"""Every saved API sample (20 per agency) must map cleanly, plus edge cases for each mapper.

The samples are real payloads from research/api-exploration; if an agency changes shape,
re-save samples and these tests show what broke."""

import json
from datetime import date
from pathlib import Path

import pytest

from recall_radar.core.identifiers import normalize_model, normalize_upc
from recall_radar.models import RecallSource, Severity
from recall_radar.sources import cpsc, nhtsa, openfda
from recall_radar.sources.base import shorten

SAMPLES = Path(__file__).resolve().parents[2] / "research/api-exploration/data/samples"


def samples(folder: str) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((SAMPLES / folder).glob("*.json"))]


@pytest.mark.parametrize("rec", samples("cpsc"), ids=lambda r: str(r["RecallNumber"]))
def test_every_cpsc_sample_maps(rec):
    r = cpsc.normalize(rec)
    assert r.source is RecallSource.cpsc
    assert r.source_id == str(rec["RecallNumber"])
    assert r.title and len(r.title) < 500
    assert isinstance(r.recall_date, date) and 2000 < r.recall_date.year < 2100
    assert r.source_updated_at is None or r.source_updated_at.tzinfo is not None
    assert r.url is None or r.url.startswith("https://")
    assert r.raw is rec


@pytest.mark.parametrize("rec", samples("openfda"), ids=lambda r: r.get("recall_number", "?"))
def test_every_fda_sample_maps(rec):
    r = openfda.normalize(rec)
    assert r.source is RecallSource.fda
    assert r.source_id and r.source_id != "N/A" and len(r.source_id) <= 64
    assert r.category in {"food", "drug", "device"}
    expected = {
        "Class I": Severity.critical,
        "Class II": Severity.medium,
        "Class III": Severity.low,
    }
    assert r.severity is expected.get(rec.get("classification"))  # unclassified: None
    assert r.title.endswith("…") or len(r.title) <= 140
    assert r.recall_date is None or r.recall_date <= date(2027, 12, 31)


def test_nhtsa_samples_group_by_campaign():
    recs = samples("nhtsa")
    items = nhtsa.normalize_many(recs)
    assert len({r["NHTSACampaignNumber"] for r in recs}) == len(items)
    assert all(r.vehicles and r.category == "vehicle" for r in items)
    assert all(v.make == v.make.upper() for r in items for v in r.vehicles)


@pytest.mark.parametrize(
    ("hazard", "severity"),
    [
        ([{"Name": "Fire and burn hazards"}], Severity.critical),
        ([{"Name": "Risk of serious injury or death"}], Severity.critical),
        ([{"Name": "Suffocation hazard"}], Severity.critical),
        ([{"Name": "Laceration hazard"}], None),  # left for the LLM to classify
        ([], None),
    ],
)
def test_cpsc_severity_heuristic(hazard, severity):
    rec = samples("cpsc")[0] | {"Hazards": hazard}
    assert cpsc.normalize(rec).severity is severity


def test_cpsc_missing_optional_fields():
    rec = {"RecallNumber": 1, "Title": None, "Images": None, "Hazards": None, "RecallDate": None}
    r = cpsc.normalize(rec)
    assert r.title == "Untitled CPSC recall"
    assert r.recall_date is None and r.image_url is None and r.hazard is None


@pytest.mark.parametrize(
    ("cls", "sev"),
    [("Class I", Severity.critical), ("Class II", Severity.medium), ("Class III", Severity.low),
     ("Not Yet Classified", None)],
)  # fmt: skip
def test_fda_classification_to_severity(cls, sev):
    rec = samples("openfda")[0] | {"classification": cls}
    assert openfda.normalize(rec).severity is sev


def test_fda_pending_ids_differ_per_product():
    base = samples("openfda")[0] | {"recall_number": "N/A"}
    a = openfda.normalize(base | {"product_description": "Product A"})
    b = openfda.normalize(base | {"product_description": "Product B"})
    assert a.source_id != b.source_id


def test_nhtsa_day_first_dates_and_components():
    rec = samples("nhtsa")[0] | {
        "ReportReceivedDate": "03/11/2023",
        "Component": "STEERING:HYDRAULIC POWER ASSIST:PUMP",
    }
    [r] = nhtsa.normalize_many([rec])
    assert r.recall_date == date(2023, 11, 3)  # 3 November, not 11 March
    assert r.title.endswith("Steering › Hydraulic power assist › Pump")


@pytest.mark.parametrize(
    ("value", "expected"),
    [("MMT-8062", "MMT8062"), (" tl 1302z ", "TL1302Z"), ("—", None), (None, None)],
)
def test_normalize_model(value, expected):
    assert normalize_model(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0 75465 11111 0", "075465111110"), ("1234567", None), ("123456789012345", None),
     ("00885825003838", "00885825003838")],
)  # fmt: skip
def test_normalize_upc(value, expected):
    assert normalize_upc(value) == expected


def test_shorten_cuts_on_word_boundary():
    assert shorten("a " * 100, 10) == "a a a a a…"
    assert shorten("  spaced\n out  ") == "spaced out"
