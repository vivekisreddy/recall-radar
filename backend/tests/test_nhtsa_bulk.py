"""The NHTSA FLAT_RCL bulk loader, tested on a small saved sample so no network is needed."""

import io
import zipfile
from datetime import date

import httpx
from conftest import FIXTURES, load_fixture

from recall_radar.ingest.run import _fetch, ingest
from recall_radar.models import RecallSource, Severity
from recall_radar.sources import nhtsa
from recall_radar.sources.base import VehicleRef

START, END = date(2020, 1, 1), date(2026, 12, 31)


def sample_text() -> str:
    return (FIXTURES / "nhtsa_flat_rcl_sample.txt").read_text(encoding="utf-8")


def sample_zip(text: str | None = None) -> bytes:
    """The real file is UTF-8, so encode the sample the same way."""
    text = sample_text() if text is None else text
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("FLAT_RCL_POST_2010.txt", text.encode("utf-8"))
    return buf.getvalue()


def by_id(recalls):
    return {r.source_id: r for r in recalls}


def test_parse_skips_malformed_rows():
    rows = nhtsa.parse_flat_file(sample_text().splitlines())
    assert len(rows) == 6  # the trailing junk line is dropped


def test_parse_keeps_only_the_requested_window():
    rows = nhtsa.parse_flat_file(sample_text().splitlines(), START, END)
    assert "15V001000" not in {r["NHTSACampaignNumber"] for r in rows}
    assert len(rows) == 5


def test_rows_use_the_same_shape_as_the_api():
    row = nhtsa.parse_flat_file(sample_text().splitlines())[0]
    api = load_fixture("nhtsa_23V787000_two_years.json")[0]
    for key in ("Manufacturer", "NHTSACampaignNumber", "ReportReceivedDate", "Component"):
        assert row[key] == api[key]
    assert (row["Make"], row["Model"], row["ModelYear"]) == ("JEEP", "WRANGLER", "2021")


def test_bulk_groups_campaigns_through_the_normalizer():
    recalls = nhtsa.normalize_many(nhtsa.parse_bulk_zip(sample_zip(), START, END))
    assert [r.source_id for r in recalls] == ["23V787000", "24V111000", "22E050000"]

    jeep = by_id(recalls)["23V787000"]
    assert jeep.recall_date == date(2023, 11, 22)
    assert jeep.severity is Severity.critical  # PARK_OUTSIDE = Y
    assert jeep.vehicles == [  # the duplicated 2022 row collapses
        VehicleRef("JEEP", "WRANGLER", 2021),
        VehicleRef("JEEP", "WRANGLER", 2022),
    ]
    api = nhtsa.normalize_many(load_fixture("nhtsa_23V787000_two_years.json"))[0]
    assert jeep.title == api.title


def test_do_not_drive_is_critical_and_non_ascii_text_survives():
    toyota = by_id(nhtsa.normalize_many(nhtsa.parse_bulk_zip(sample_zip())))["24V111000"]
    assert toyota.severity is Severity.critical  # DO_NOT_DRIVE = Y
    assert toyota.recall_date == date(2024, 3, 1)
    assert "engage – the door" in toyota.raw["Summary"]  # en dash decoded, not mangled


def test_stray_cp1252_control_characters_are_repaired():
    # The real file has these inside otherwise valid UTF-8.
    text = sample_text().replace("engage –", "engage \x96 driver\x92s\x81 side")
    toyota = by_id(nhtsa.normalize_many(nhtsa.parse_bulk_zip(sample_zip(text))))["24V111000"]
    assert "engage – driver’s side" in toyota.raw["Summary"]


def test_car_seat_has_a_category_and_no_vehicles():
    seat = by_id(nhtsa.normalize_many(nhtsa.parse_bulk_zip(sample_zip())))["22E050000"]
    assert seat.category == "child_seat"
    assert seat.vehicles == []
    assert seat.severity is None


def test_fetch_bulk_downloads_and_parses_without_the_network():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, content=sample_zip())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    rows = nhtsa.fetch_bulk(START, END, client=client)
    assert requests == [nhtsa.BULK_URL]
    assert len(rows) == 5


def test_ingest_fetch_uses_the_bulk_file(monkeypatch):
    monkeypatch.setattr(nhtsa, "download_bulk", lambda client=None: sample_zip())
    fetched, items = _fetch(RecallSource.nhtsa, START, END)
    assert fetched == 5  # rows
    assert len(items) == 3  # campaigns


def test_ingest_run_is_idempotent(db, monkeypatch):
    monkeypatch.setattr(nhtsa, "download_bulk", lambda client=None: sample_zip())
    first = ingest(db, RecallSource.nhtsa, START, END)
    assert (first.fetched, first.new_recalls, first.updated_recalls, first.errors) == (5, 3, 0, 0)
    second = ingest(db, RecallSource.nhtsa, START, END)
    assert (second.new_recalls, second.updated_recalls, second.errors) == (0, 0, 0)
