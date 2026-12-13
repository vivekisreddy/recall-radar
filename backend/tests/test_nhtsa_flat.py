"""NHTSA bulk file parser: layout, grouping by campaign, vehicles vs products, date filter."""

import zipfile
from datetime import date

import pytest
from sqlalchemy import select

from recall_radar.ingest.run import ingest
from recall_radar.ingest.upsert import upsert_recalls
from recall_radar.models import Recall, RecallSource, Severity
from recall_radar.sources import nhtsa_flat
from recall_radar.sources.base import VehicleRef

_n = 0


def line(fields: int = 29, **values: str) -> str:
    """One FLAT_RCL row, defaults shaped like a real vehicle recall."""
    global _n
    _n += 1
    row = {
        "RECORD_ID": str(_n),
        "CAMPNO": "23V787000",
        "MAKETXT": "JEEP",
        "MODELTXT": "WRANGLER",
        "YEARTXT": "2021",
        "MFGCAMPNO": "Z03",
        "COMPNAME": "ELECTRICAL SYSTEM:BATTERY",
        "MFGNAME": "Chrysler (FCA US, LLC)",
        "BGMAN": "20200801",
        "ENDMAN": "20230531",
        "RCLTYPECD": "V",
        "POTAFF": "32125",
        "ODATE": "20231227",
        "INFLUENCED_BY": "MFR",
        "MFGTXT": "Chrysler (FCA US, LLC)",
        "RCDATE": "20231116",
        "DATEA": "20231117",
        "RPNO": "",
        "FMVSS": "",
        "DESC_DEFECT": "The high voltage battery may fail internally.",
        "CONEQUENCE_DEFECT": "A battery fire increases the risk of injury.",
        "CORRECTIVE_ACTION": "Dealers will update the battery software.",
        "NOTES": "",
        "RCL_CMPT_ID": "000038039000216701000000202",
        "MFR_COMP_NAME": "",
        "MFR_COMP_DESC": "",
        "MFR_COMP_PTNO": "",
        "DO_NOT_DRIVE": "No",
        "PARK_OUTSIDE": "Yes",
    } | values
    return "\t".join(list(row.values())[:fields]) + "\r\n"


def write(tmp_path, *lines: str, zipped: bool = False):
    txt = tmp_path / "FLAT_RCL_POST_2010.txt"
    txt.write_bytes("".join(lines).encode("cp1252"))
    if not zipped:
        return txt
    zpath = tmp_path / "FLAT_RCL_POST_2010.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.write(txt, txt.name)
    return zpath


def test_rows_of_one_campaign_become_one_recall_with_many_vehicles(tmp_path):
    path = write(
        tmp_path,
        line(),
        line(YEARTXT="2022"),
        line(MODELTXT="GRAND CHEROKEE", YEARTXT="2022"),
        line(YEARTXT="2022"),  # duplicate vehicle row
    )
    rows, items = nhtsa_flat.load(path)
    assert rows == 4
    assert len(items) == 1
    r = items[0]
    assert r.source is RecallSource.nhtsa and r.source_id == "23V787000"
    assert r.vehicles == [
        VehicleRef("JEEP", "WRANGLER", 2021),
        VehicleRef("JEEP", "WRANGLER", 2022),
        VehicleRef("JEEP", "GRAND CHEROKEE", 2022),
    ]
    assert r.title == "Chrysler (FCA US, LLC): Electrical system › Battery"
    assert r.recall_date == date(2023, 11, 16)
    assert r.category == "vehicle"
    assert r.severity is Severity.critical  # PARK_OUTSIDE = Yes
    assert r.hazard.startswith("A battery fire")
    assert r.remedy.startswith("Dealers will")
    assert r.url.endswith("nhtsaId=23V787000")
    assert r.structured_by == nhtsa_flat.STRUCTURED_BY
    assert r.raw["ROWS"] == 4 and "MAKETXT" not in r.raw


def test_child_seats_and_equipment_become_products_not_vehicles(tmp_path):
    path = write(
        tmp_path,
        line(CAMPNO="24C001000", RCLTYPECD="C", MAKETXT="GRACO", MODELTXT="SNUGRIDE 35",
             YEARTXT="9999", COMPNAME="CHILD SEAT", BGMAN="20230101", ENDMAN="20230630",
             PARK_OUTSIDE="", DO_NOT_DRIVE=""),
        line(CAMPNO="24C001000", RCLTYPECD="C", MAKETXT="GRACO", MODELTXT="SNUGRIDE 40",
             YEARTXT="9999", COMPNAME="CHILD SEAT"),
        line(CAMPNO="24T002000", RCLTYPECD="T", MAKETXT="ACME TIRE", MODELTXT="ROADMAX",
             YEARTXT="9999", COMPNAME="TIRES"),
    )  # fmt: skip
    _, items = nhtsa_flat.load(path)
    seat, tire = sorted(items, key=lambda r: r.source_id)
    assert seat.category == "child_seat" and tire.category == "tire"
    assert seat.vehicles == []
    assert [(p.brand, p.model_number) for p in seat.products] == [
        ("GRACO", "SNUGRIDE 35"),
        ("GRACO", "SNUGRIDE 40"),
    ]
    assert seat.products[0].date_ranges == [
        {"kind": "manufactured", "start": "2023-01-01", "end": "2023-06-30"}
    ]
    assert seat.severity is None


def test_vehicle_rows_with_unknown_year_are_skipped_not_crashed(tmp_path):
    _, items = nhtsa_flat.load(write(tmp_path, line(YEARTXT="9999"), line()))
    assert items[0].vehicles == [VehicleRef("JEEP", "WRANGLER", 2021)]


def test_reads_zip_and_cp1252(tmp_path):
    path = write(tmp_path, line(MFGNAME="Citroën S.A."), zipped=True)
    _, items = nhtsa_flat.load(path)
    assert items[0].title.startswith("Citroën")


def test_older_24_field_layout_still_parses(tmp_path):
    _, items = nhtsa_flat.load(write(tmp_path, line(fields=24)))
    assert items[0].severity is None  # no park-outside column in old files


def test_since_keeps_campaigns_touched_recently(tmp_path):
    path = write(
        tmp_path,
        line(CAMPNO="15V001000", RCDATE="20150101", DATEA="20150102"),
        line(CAMPNO="15V001000", RCDATE="20150101", DATEA="20240301", YEARTXT="2016"),  # updated
        line(CAMPNO="16V002000", RCDATE="20160101", DATEA="20160102"),  # untouched
    )
    _, items = nhtsa_flat.load(path, since=date(2024, 1, 1))
    assert [r.source_id for r in items] == ["15V001000"]
    assert len(items[0].vehicles) == 2


def test_wrong_layout_fails_loudly(tmp_path):
    shifted = "\t".join(["x", *line().split("\t")]) + "\n"  # an extra leading column
    with pytest.raises(nhtsa_flat.LayoutError, match="RCL.txt"):
        nhtsa_flat.load(write(tmp_path, shifted * 3))


def test_not_a_flat_file_fails_loudly(tmp_path):
    with pytest.raises(nhtsa_flat.LayoutError):
        nhtsa_flat.load(write(tmp_path, "hello,world\n"))


def test_bulk_ingest_is_idempotent_and_marks_structured(db, tmp_path):
    path = write(
        tmp_path,
        line(),
        line(YEARTXT="2022"),
        line(CAMPNO="24C001000", RCLTYPECD="C", MAKETXT="GRACO", MODELTXT="SNUGRIDE 35",
             YEARTXT="9999"),
    )  # fmt: skip
    first = ingest(db, RecallSource.nhtsa, date(2010, 1, 1), date(2026, 12, 13), nhtsa_file=path)
    assert (first.fetched, first.new_recalls, first.errors) == (3, 2, 0)
    second = ingest(db, RecallSource.nhtsa, date(2010, 1, 1), date(2026, 12, 13), nhtsa_file=path)
    assert (second.new_recalls, second.updated_recalls) == (0, 0)

    jeep = db.scalars(select(Recall).where(Recall.source_id == "23V787000")).one()
    assert len(jeep.vehicles) == 2
    assert jeep.extracted_at is not None and jeep.extraction_model == nhtsa_flat.STRUCTURED_BY
    seat = db.scalars(select(Recall).where(Recall.source_id == "24C001000")).one()
    assert seat.products[0].model_norm == "SNUGRIDE35"


def test_new_vehicle_on_known_campaign_updates_and_restamps(db, tmp_path):
    _, items = nhtsa_flat.load(write(tmp_path, line()))
    upsert_recalls(db, items)
    _, items = nhtsa_flat.load(write(tmp_path, line(), line(YEARTXT="2024")))
    result = upsert_recalls(db, items)
    assert result.updated == 1
    recall = db.scalars(select(Recall)).one()
    assert len(recall.vehicles) == 2
    assert recall.extracted_at is not None  # still structured: it's from the source
