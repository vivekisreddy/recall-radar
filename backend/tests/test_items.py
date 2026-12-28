"""Inventory: add, list and delete items, and keep every user's items private."""

import pytest
from sqlalchemy import select
from test_auth import auth, signup

from recall_radar.models import Item

URL = "/api/v1/items"
CAR = {"vehicle_make": "Jeep", "vehicle_model": "Wrangler", "vehicle_year": 2021}


@pytest.fixture
def ada(client):
    return auth(signup(client).json()["access_token"])


@pytest.fixture
def bob(client):
    return auth(signup(client, email="bob@example.com").json()["access_token"])


def test_add_and_list_newest_first(client, ada):
    heater = client.post(URL, headers=ada, json={"brand": "Acme", "model_number": "XJ-200 b"})
    assert heater.status_code == 201
    client.post(URL, headers=ada, json={"nickname": "My car", **CAR})

    body = client.get(URL, headers=ada).json()
    assert body["total"] == 2
    assert [i["nickname"] for i in body["items"]] == ["My car", None]
    assert body["items"][1]["model_number"] == "XJ-200 b"  # shown as typed

    page = client.get(URL, headers=ada, params={"limit": 1, "offset": 1}).json()
    assert (page["total"], [i["brand"] for i in page["items"]]) == (2, ["Acme"])


def test_identifiers_are_normalized_for_matching(client, ada, db):
    payload = {
        "model_number": " XJ-200 b ",
        "upc": "0 75465 11111 0",
        "vin": "1c4hjxdg5mw123456",
        "nickname": "   ",
        **CAR,
    }
    assert client.post(URL, headers=ada, json=payload).status_code == 201
    item = db.scalars(select(Item)).one()
    assert (item.model_norm, item.upc, item.vin) == (
        "XJ200B",
        "075465111110",
        "1C4HJXDG5MW123456",
    )
    assert (item.vehicle_make, item.vehicle_model, item.vehicle_year) == ("JEEP", "WRANGLER", 2021)
    assert item.nickname is None


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "Add a brand"),
        ({"nickname": "Thing"}, "Add a brand"),  # nothing to match on
        ({"brand": "  "}, "Add a brand"),
        ({"upc": "123"}, "8 to 14 digit"),
        ({"upc": "ABC12345678"}, "8 to 14 digit"),
        ({"vin": "TOO-SHORT", **CAR}, "17 letters"),
        ({"vin": "1C4HJXDG5MW123456"}, "make, model and year"),
        ({"vehicle_make": "Jeep"}, "make, model and year"),
        ({**CAR, "vehicle_year": 21}, "1900"),
    ],
)
def test_rejects_items_that_cannot_be_matched(client, ada, payload, message):
    resp = client.post(URL, headers=ada, json=payload)
    assert resp.status_code == 422
    assert message in resp.json()["error"]["details"][0]["msg"]
    assert client.get(URL, headers=ada).json()["total"] == 0


def test_delete(client, ada):
    item_id = client.post(URL, headers=ada, json={"brand": "Acme"}).json()["id"]
    assert client.delete(f"{URL}/{item_id}", headers=ada).status_code == 204
    again = client.delete(f"{URL}/{item_id}", headers=ada)
    assert (again.status_code, again.json()["error"]["code"]) == (404, "item_not_found")


def test_users_cannot_see_or_delete_each_others_items(client, ada, bob):
    item_id = client.post(URL, headers=ada, json={"brand": "Acme"}).json()["id"]
    assert client.get(URL, headers=bob).json()["total"] == 0
    assert client.delete(f"{URL}/{item_id}", headers=bob).status_code == 404
    assert client.get(URL, headers=ada).json()["total"] == 1


def test_owner_cannot_be_set_from_the_request(client, ada, bob):
    bob_id = client.get("/api/v1/auth/me", headers=bob).json()["id"]
    client.post(URL, headers=ada, json={"brand": "Acme", "user_id": bob_id})
    assert client.get(URL, headers=bob).json()["total"] == 0


def test_sign_in_is_required(client):
    assert client.get(URL).status_code == 401
    assert client.post(URL, json={"brand": "Acme"}).status_code == 401
    assert client.delete(f"{URL}/00000000-0000-0000-0000-000000000000").status_code == 401
