"""Request IDs tie a response, its log line and any error body together."""

import json
import logging


def test_every_response_gets_a_request_id(client):
    resp = client.get("/api/v1/recalls")
    assert len(resp.headers["X-Request-ID"]) == 32


def test_caller_request_id_is_kept_if_safe(client):
    resp = client.get("/api/v1/recalls", headers={"X-Request-ID": "trace-abc.123"})
    assert resp.headers["X-Request-ID"] == "trace-abc.123"

    evil = client.get("/api/v1/recalls", headers={"X-Request-ID": "x\ninjected log line"})
    assert evil.headers["X-Request-ID"] != "x\ninjected log line"


def test_error_body_carries_the_same_request_id(client):
    resp = client.get("/api/v1/auth/me")
    assert resp.json()["error"]["request_id"] == resp.headers["X-Request-ID"]


def test_access_log_line(client, caplog):
    with caplog.at_level(logging.INFO, logger="recall_radar.access"):
        resp = client.get("/api/v1/recalls/stats")
    record = next(r for r in caplog.records if r.name == "recall_radar.access")
    assert record.request_id == resp.headers["X-Request-ID"]
    assert (record.method, record.path, record.status) == ("GET", "/api/v1/recalls/stats", 200)
    assert record.duration_ms >= 0
    json.dumps(record.__dict__, default=str)  # serialisable by the JSON log formatter
