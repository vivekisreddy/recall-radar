"""Matching items to recalls, the rematch task and the matches API. Needs a real Postgres
(see conftest.py); no network and no Redis."""

import uuid

import pytest
from sqlalchemy import delete, select
from test_api import seed
from test_auth import auth, signup

from recall_radar import matching
from recall_radar.config import get_settings
from recall_radar.core.identifiers import normalize_model, normalize_upc
from recall_radar.db import SessionLocal
from recall_radar.extract.run import extract_recall
from recall_radar.extract.schema import ExtractedProduct, Extraction
from recall_radar.matching import match_item, rematch
from recall_radar.models import (
    Item,
    Match,
    MatchStatus,
    Recall,
    RecallProduct,
    RecallSource,
    RecallVehicle,
    User,
)
from recall_radar.workers import tasks

URL = "/api/v1/matches"


@pytest.fixture
def recalls(db):
    """The three seeded recalls, with an extracted product on the CPSC one."""
    seed(db)
    by_source = {r.source: r for r in db.scalars(select(Recall))}
    by_source[RecallSource.cpsc].products.append(
        RecallProduct(
            brand="Acme",
            product_name="Space heater",
            model_number="XJ-200 B",
            model_norm="XJ200B",
            upc="075465111110",
        )
    )
    db.commit()
    return by_source


@pytest.fixture
def owner(db):
    user = User(email="ada@example.com")
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def add_item(db, owner):
    def add(**fields):
        if "model_number" in fields:
            fields["model_norm"] = normalize_model(fields["model_number"])
        if "upc" in fields:
            fields["upc"] = normalize_upc(fields["upc"])
        item = Item(user_id=owner.id, **fields)
        db.add(item)
        db.commit()
        return item

    return add


def matched(db, item):
    db.expire_all()  # the matcher writes with SQL, so re-read instead of trusting cached rows
    return db.scalars(select(Match).where(Match.item_id == item.id)).all()


def test_upc_match_is_exact_and_explains_itself(db, recalls, add_item):
    item = add_item(upc="0 75465 11111 0")
    assert match_item(db, item).matches == 1
    (match,) = matched(db, item)
    assert match.recall_id == recalls[RecallSource.cpsc].id
    assert match.recall_product_id == recalls[RecallSource.cpsc].products[0].id
    assert match.confidence == pytest.approx(0.98)
    assert match.reasons["signals"] == ["upc"]
    assert match.status is MatchStatus.active


def test_upc_matches_its_ean13_form_but_not_a_different_code(db, recalls, add_item):
    assert match_item(db, add_item(upc="0075465111110")).matches == 1
    assert match_item(db, add_item(upc="075465111127")).matches == 0


@pytest.mark.parametrize(
    ("fields", "confidence"),
    [
        ({"brand": "Acme", "model_number": "xj 200-b"}, 0.9),
        ({"brand": "Acme Brands Inc", "model_number": "XJ200B"}, 0.9),
        ({"model_number": "XJ200B"}, 0.7),  # no brand to confirm it
        ({"brand": "Other Co", "model_number": "XJ200B"}, None),  # same model, different brand
        ({"brand": "Acme", "model_number": "XJ200"}, None),  # near miss is not a match
        ({"brand": "Acme", "nickname": "no identifiers"}, None),
    ],
)
def test_model_number_match_depends_on_the_brand(db, recalls, add_item, fields, confidence):
    item = add_item(**fields)
    match_item(db, item)
    found = matched(db, item)
    if confidence is None:
        assert found == []
    else:
        assert [m.confidence for m in found] == [pytest.approx(confidence)]
        assert found[0].reasons["signals"] == ["model_number"]


def test_very_short_model_numbers_are_ignored(db, recalls, add_item):
    recalls[RecallSource.cpsc].products.append(RecallProduct(model_number="A1", model_norm="A1"))
    db.commit()
    assert match_item(db, add_item(model_number="A1")).matches == 0


def test_upc_and_model_on_one_recall_make_a_single_match(db, recalls, add_item):
    item = add_item(brand="Acme", model_number="XJ-200 B", upc="075465111110")
    assert match_item(db, item).matches == 1
    (match,) = matched(db, item)
    assert match.reasons["signals"] == ["upc", "model_number"]
    assert match.confidence == pytest.approx(0.98)  # the strongest signal wins


@pytest.mark.parametrize(
    ("make", "model", "year", "expected"),
    [
        ("JEEP", "WRANGLER", 2021, 1),
        ("JEEP", "Wrangler", 2022, 1),
        ("JEEP", "WRANGLER", 2020, 0),  # the campaign covers 2021 and 2022 only
        ("JEEP", "COMPASS", 2021, 0),
        ("FORD", "WRANGLER", 2021, 0),
    ],
)
def test_vehicle_match_needs_make_model_year(db, recalls, add_item, make, model, year, expected):
    item = add_item(
        vehicle_make=make, vehicle_model=model.upper(), vehicle_year=year, vin="1C4HJXDG5MW123456"
    )
    assert match_item(db, item).matches == expected
    assert [m.reasons["signals"] for m in matched(db, item)] == [["vehicle"]] * expected


def test_vehicle_model_ignores_hyphens(db, recalls, add_item):
    recalls[RecallSource.nhtsa].vehicles.append(
        RecallVehicle(make="FORD", model="F-150", model_year=2021)
    )
    db.commit()
    item = add_item(vehicle_make="FORD", vehicle_model="F150", vehicle_year=2021)
    assert match_item(db, item).matches == 1


@pytest.mark.parametrize(
    ("typed_make", "typed_model", "make", "model"),
    [
        ("MERCEDES", "C300", "MERCEDES-BENZ", "C 300"),
        ("MERCEDES-BENZ", "C300", "MERCEDES BENZ", "C300"),  # NHTSA uses both spellings
        ("CHEVY", "TAHOE", "CHEVROLET", "TAHOE"),
        ("VW", "JETTA", "VOLKSWAGEN", "JETTA"),
        ("RAM", "RAM 1500", "RAM", "1500"),
    ],
)
def test_vehicles_match_the_way_people_write_them(
    db, recalls, add_item, typed_make, typed_model, make, model
):
    recalls[RecallSource.nhtsa].vehicles.append(
        RecallVehicle(make=make, model=model, model_year=2019)
    )
    db.commit()
    item = add_item(vehicle_make=typed_make, vehicle_model=typed_model, vehicle_year=2019)
    assert match_item(db, item).matches == 1


def test_upc_matches_a_notice_that_dropped_the_leading_zero(db, recalls, add_item):
    recalls[RecallSource.cpsc].products[0].upc = "75465111110"
    db.commit()
    assert match_item(db, add_item(upc="075465111110")).matches == 1


def test_an_item_deleted_mid_run_does_not_stop_the_others(db, recalls, add_item, monkeypatch):
    for _ in range(3):
        add_item(upc="075465111110")
    find, deleted = matching.find_candidates, []

    def delete_first_item_after_finding(session, item):
        found = find(session, item)
        if not deleted:
            deleted.append(item.id)
            with SessionLocal() as other:
                other.execute(delete(Item).where(Item.id == item.id))
                other.commit()
        return found

    monkeypatch.setattr(matching, "find_candidates", delete_first_item_after_finding)
    result = rematch(db)
    assert (result.items, result.new) == (2, 2)


def test_a_recall_for_a_sub_type_is_a_weaker_match(db, recalls, add_item):
    for vehicle in recalls[RecallSource.nhtsa].vehicles:
        vehicle.applies_to = "Plug-In Hybrid (4xe)"
    db.commit()
    item = add_item(vehicle_make="JEEP", vehicle_model="WRANGLER", vehicle_year=2021)
    match_item(db, item)
    (match,) = matched(db, item)
    assert match.confidence == pytest.approx(0.6)
    assert match.reasons["applies_to"] == "Plug-In Hybrid (4xe)"


def test_rematching_is_idempotent_and_keeps_what_the_user_decided(db, recalls, add_item):
    item = add_item(upc="075465111110")
    assert (match_item(db, item).new, match_item(db, item).new) == (1, 0)
    (match,) = matched(db, item)
    match.status = MatchStatus.dismissed
    db.commit()

    match_item(db, item)
    (again,) = matched(db, item)
    assert (again.id, again.status) == (match.id, MatchStatus.dismissed)


def test_matches_that_stop_holding_are_removed_unless_dismissed(db, recalls, add_item):
    gone = add_item(upc="075465111110")
    kept = add_item(upc="075465111110")
    match_item(db, gone)
    match_item(db, kept)
    dismissed = matched(db, kept)[0]
    dismissed.status = MatchStatus.dismissed
    db.commit()

    recalls[RecallSource.cpsc].products[0].upc = None  # the agency corrected the notice
    db.commit()
    match_item(db, gone)
    match_item(db, kept)
    assert matched(db, gone) == []
    assert [m.id for m in matched(db, kept)] == [dismissed.id]


def test_rematch_covers_every_item_and_skips_deleted_ones(db, recalls, add_item):
    add_item(upc="075465111110")
    add_item(vehicle_make="JEEP", vehicle_model="WRANGLER", vehicle_year=2022)
    add_item(brand="Nobody", nickname="no match")
    result = rematch(db)
    assert (result.items, result.matches, result.new) == (3, 2, 2)
    assert rematch(db).new == 0
    assert rematch(db, uuid.uuid4()).items == 0


def test_matches_survive_re_extraction_and_keep_the_user_decision(db, recalls, add_item):
    dismissed, active = add_item(upc="075465111110"), add_item(upc="075465111110")
    match_item(db, dismissed)
    match_item(db, active)
    (match,) = matched(db, dismissed)
    match.status = MatchStatus.dismissed
    db.commit()

    # The agency revised the notice: the product rows are replaced by a fresh extraction.
    cpsc = recalls[RecallSource.cpsc]
    revised = Extraction(products=[ExtractedProduct(brand="Acme", upc="0 75465 11111 0")])
    extract_recall(db, cpsc, lambda text: revised, "test-model")
    assert [m.recall_product_id for m in matched(db, dismissed)] == [None]
    assert [m.recall_product_id for m in matched(db, active)] == [None]

    assert rematch(db).new == 0  # nothing is new, so nobody is alerted again
    (kept,) = matched(db, dismissed)
    assert (kept.id, kept.status) == (match.id, MatchStatus.dismissed)
    assert kept.recall_product_id == cpsc.products[0].id
    assert [m.status for m in matched(db, active)] == [MatchStatus.active]


def test_a_re_extraction_that_drops_the_identifier_removes_only_active_matches(
    db, recalls, add_item
):
    gone, kept = add_item(upc="075465111110"), add_item(upc="075465111110")
    match_item(db, gone)
    match_item(db, kept)
    matched(db, kept)[0].status = MatchStatus.dismissed
    db.commit()

    nothing = Extraction(products=[])
    extract_recall(db, recalls[RecallSource.cpsc], lambda text: nothing, "test-model")
    rematch(db)
    assert matched(db, gone) == []
    assert [m.status for m in matched(db, kept)] == [MatchStatus.dismissed]


def test_two_vehicle_rows_on_one_recall_explain_the_strongest(db, recalls, add_item):
    recalls[RecallSource.nhtsa].vehicles += [
        RecallVehicle(make="FORD", model="F-150", model_year=2021, applies_to="Raptor"),
        RecallVehicle(make="FORD", model="F150", model_year=2021),
    ]
    db.commit()
    match_item(db, add_item(vehicle_make="FORD", vehicle_model="F150", vehicle_year=2021))
    (match,) = db.scalars(select(Match)).all()
    assert match.confidence == pytest.approx(0.9)
    assert match.reasons["applies_to"] is None


def test_rematch_task_runs_on_one_item_or_all(db, recalls, add_item, monkeypatch):
    queued = []
    monkeypatch.setattr(tasks.send_alerts, "delay", lambda *a: queued.append(a))
    item = add_item(upc="075465111110")
    add_item(vehicle_make="JEEP", vehicle_model="WRANGLER", vehicle_year=2021)
    assert tasks.rematch_inventory(str(item.id)) == {"items": 1, "matches": 1, "new": 1}
    assert tasks.rematch_inventory() == {"items": 2, "matches": 2, "new": 1}
    assert tasks.rematch_inventory() == {"items": 2, "matches": 2, "new": 0}
    assert queued == [(), ()]  # alerts are queued only when a run found something new


def test_ingest_and_extraction_queue_the_next_step_only_when_something_changed(db, monkeypatch):
    queued = []
    for task in (tasks.rematch_inventory, tasks.extract_recall_fields):
        monkeypatch.setattr(task, "delay", lambda *a, name=task.name: queued.append(name))
    rematch_name, extract_name = tasks.rematch_inventory.name, tasks.extract_recall_fields.name

    class Run:
        fetched = errors = 0
        new_recalls = updated_recalls = 0

    run = Run()
    monkeypatch.setattr(tasks, "ingest", lambda *a: run)
    tasks.ingest_source("cpsc")
    assert queued == []

    run.new_recalls = 2
    tasks.ingest_source("cpsc")  # no Anthropic key: extraction is not queued
    assert queued == [rematch_name]

    queued.clear()
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")
    tasks.ingest_source("cpsc")
    tasks.ingest_source("nhtsa")  # vehicles arrive structured: nothing to extract
    assert queued == [rematch_name, extract_name, rematch_name]

    queued.clear()
    monkeypatch.setattr(tasks, "extract_pending", lambda *a, **k: (0, 0))
    assert tasks.extract_recall_fields() == {"extracted": 0, "failed": 0}
    assert queued == []
    monkeypatch.setattr(tasks, "extract_pending", lambda *a, **k: (3, 1))
    assert tasks.extract_recall_fields() == {"extracted": 3, "failed": 1}
    assert queued == [rematch_name]
    queued.clear()
    monkeypatch.setattr(tasks, "extract_pending", lambda *a, **k: (50, 0))
    tasks.extract_recall_fields()  # a full batch means more may be waiting
    assert queued == [rematch_name, extract_name]


def test_extraction_task_does_nothing_without_an_api_key(db, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("must not run")

    monkeypatch.setattr(tasks, "extract_pending", boom)
    assert "skipped" in tasks.extract_recall_fields()


# --- API ------------------------------------------------------------------


@pytest.fixture
def ada(client):
    return auth(signup(client).json()["access_token"])


@pytest.fixture
def bob(client):
    return auth(signup(client, email="bob@example.com").json()["access_token"])


def test_adding_an_item_finds_its_matches(client, recalls, ada):
    client.post("/api/v1/items", headers=ada, json={"brand": "Acme", "model_number": "XJ-200 B"})
    client.post("/api/v1/items", headers=ada, json={"brand": "Nobody", "model_number": "ZZ-999"})

    body = client.get(URL, headers=ada).json()
    assert body["total"] == 1
    (match,) = body["items"]
    assert match["recall"]["source"] == "cpsc"
    assert match["item"]["model_number"] == "XJ-200 B"
    assert match["confidence"] == pytest.approx(0.9)
    assert match["reasons"]["signals"] == ["model_number"]
    assert match["status"] == "active"


def test_item_is_still_saved_when_the_queue_is_down(client, ada, monkeypatch):
    def down(*args, **kwargs):
        raise ConnectionError("redis is unreachable")

    monkeypatch.setattr(tasks.rematch_inventory, "apply_async", down)
    resp = client.post("/api/v1/items", headers=ada, json={"brand": "Acme"})
    assert resp.status_code == 201
    assert client.get("/api/v1/items", headers=ada).json()["total"] == 1


def test_matches_are_private_filterable_and_paged(client, db, recalls, ada, bob):
    for _ in range(2):
        client.post("/api/v1/items", headers=ada, json={"upc": "075465111110"})
    assert client.get(URL, headers=bob).json()["total"] == 0

    page = client.get(URL, headers=ada, params={"limit": 1, "offset": 1}).json()
    assert (page["total"], len(page["items"])) == (2, 1)

    first = db.scalars(select(Match)).first()
    first.status = MatchStatus.dismissed
    db.commit()
    assert client.get(URL, headers=ada).json()["total"] == 1
    dismissed = client.get(URL, headers=ada, params={"status": "dismissed"}).json()
    assert [m["id"] for m in dismissed["items"]] == [str(first.id)]

    assert client.get(URL, headers=ada, params={"status": "bogus"}).status_code == 422


def test_dismiss_and_undismiss_move_a_match_between_lists(client, recalls, ada):
    client.post("/api/v1/items", headers=ada, json={"upc": "075465111110"})
    (match,) = client.get(URL, headers=ada).json()["items"]

    dismissed = client.post(f"{URL}/{match['id']}/dismiss", headers=ada)
    assert dismissed.status_code == 200
    assert dismissed.json()["status"] == "dismissed"
    assert client.get(URL, headers=ada).json()["total"] == 0
    shown = client.get(URL, headers=ada, params={"status": "dismissed"}).json()
    assert [m["id"] for m in shown["items"]] == [match["id"]]
    assert client.post(f"{URL}/{match['id']}/dismiss", headers=ada).status_code == 200  # repeat

    restored = client.post(f"{URL}/{match['id']}/undismiss", headers=ada)
    assert restored.json()["status"] == "active"
    assert client.get(URL, headers=ada).json()["total"] == 1


def test_a_dismissed_match_stays_dismissed_when_the_inventory_is_rematched(
    client, db, recalls, ada
):
    client.post("/api/v1/items", headers=ada, json={"upc": "075465111110"})
    (match,) = client.get(URL, headers=ada).json()["items"]
    client.post(f"{URL}/{match['id']}/dismiss", headers=ada)

    assert tasks.rematch_inventory()["new"] == 0
    assert client.get(URL, headers=ada).json()["total"] == 0
    assert client.get(URL, headers=ada, params={"status": "dismissed"}).json()["total"] == 1


def test_matches_can_only_be_changed_by_their_owner_and_not_once_resolved(
    client, db, recalls, ada, bob
):
    client.post("/api/v1/items", headers=ada, json={"upc": "075465111110"})
    (match,) = client.get(URL, headers=ada).json()["items"]

    for action in ("dismiss", "undismiss"):
        theirs = client.post(f"{URL}/{match['id']}/{action}", headers=bob)
        assert theirs.status_code == 404
        assert theirs.json()["error"]["code"] == "match_not_found"
        assert client.post(f"{URL}/{uuid.uuid4()}/{action}", headers=ada).status_code == 404
    assert client.get(URL, headers=ada).json()["total"] == 1

    db.scalars(select(Match)).one().status = MatchStatus.resolved
    db.commit()
    resolved = client.post(f"{URL}/{match['id']}/dismiss", headers=ada)
    assert (resolved.status_code, resolved.json()["error"]["code"]) == (409, "match_resolved")
    assert client.post(f"{URL}/{match['id']}/undismiss", headers=ada).status_code == 409


def test_sign_in_is_required(client):
    assert client.get(URL).status_code == 401
    assert client.post(f"{URL}/{uuid.uuid4()}/dismiss").status_code == 401
