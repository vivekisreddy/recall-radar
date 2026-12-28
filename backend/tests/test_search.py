"""Recall search through the API. Needs a real Postgres (see conftest.py)."""

import pytest
from sqlalchemy import select
from test_api import seed

from recall_radar.models import Recall, RecallProduct, RecallSource, RecallVehicle


@pytest.fixture
def search(client, db):
    seed(db)
    cpsc = db.scalars(select(Recall).where(Recall.source == RecallSource.cpsc)).one()
    cpsc.products.append(
        RecallProduct(
            brand="Acme",
            product_name="Space heater",
            model_number="XJ-200 B",
            model_norm="XJ200B",
            upc="075465111110",
        )
    )
    nhtsa = db.scalars(select(Recall).where(Recall.source == RecallSource.nhtsa)).one()
    nhtsa.vehicles += [
        RecallVehicle(make="JEEP", model="COMPASS", model_year=2019),
        RecallVehicle(make="FORD", model="F-150", model_year=2021),
        RecallVehicle(make="TOYOTA", model="RAV4", model_year=2021),
    ]
    db.commit()

    def run(q, **params):
        resp = client.get("/api/v1/recalls", params={"q": q, **params})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == len(body["items"])
        return [r["source"] for r in body["items"]]

    return run


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("23v787000", ["nhtsa"]),  # campaign number, any case
        ("H-0016-2027", ["fda"]),
        ("jeep wrangler 2021", ["nhtsa"]),  # vehicle, any case and order
        ("2021 Wrangler", ["nhtsa"]),
        ("jeep compass 2021", []),  # only the 2019 Compass is covered
        ("f-150 2021", ["nhtsa"]),  # hyphens don't matter, on either side
        ("f150 2021", ["nhtsa"]),
        ("rav-4", ["nhtsa"]),
        ("batteries", ["nhtsa"]),  # stemmed word from the free text
        ("acme heater", ["cpsc"]),  # extracted brand + product
        ("xj200", ["cpsc"]),  # partial model number, punctuation ignored
        ("0 75465 11111 0", ["cpsc"]),  # UPC as printed on the label
        ("zzzznothing", []),
        ("the", []),
        ("%", []),
        ("\"unbalanced -( & | '", []),
        ("nul\x00byte", []),
    ],
)
def test_search(search, q, expected):
    assert search(q) == expected


def test_blank_search_lists_everything(search):
    assert len(search("   ")) == 3


def test_search_combines_with_the_agency_filter(search):
    assert search("wrangler", source="nhtsa") == ["nhtsa"]
    assert search("wrangler", source="fda") == []


def test_overlong_search_is_rejected(client, db):
    assert client.get("/api/v1/recalls", params={"q": "x" * 101}).status_code == 422
