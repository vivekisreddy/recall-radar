"""Backfill windows, resume, retries and openFDA's 25K paging limit, against fake HTTP."""

import re
from datetime import date

import httpx
from conftest import load_fixture
from sqlalchemy import func, select

from recall_radar.ingest.backfill import backfill, year_windows
from recall_radar.models import IngestionRun, Recall, RecallSource
from recall_radar.sources import openfda
from recall_radar.sources.base import get_with_retry


def test_year_windows_stop_at_today():
    w = year_windows(2024, date(2026, 3, 5))
    assert w == [
        (date(2024, 1, 1), date(2024, 12, 31)),
        (date(2025, 1, 1), date(2025, 12, 31)),
        (date(2026, 1, 1), date(2026, 3, 5)),
    ]


def cpsc_transport(calls: list, fail_years: set[int] = frozenset()):
    template = load_fixture("cpsc_27024.json")

    def handler(request: httpx.Request) -> httpx.Response:
        start = request.url.params["RecallDateStart"]
        year = int(start[:4])
        calls.append(year)
        if year in fail_years:
            return httpx.Response(500)
        # Two recalls per year, ids unique per year.
        return httpx.Response(
            200,
            json=[
                template | {"RecallNumber": f"{year}{n}", "RecallDate": f"{year}-06-0{n}T00:00:00"}
                for n in (1, 2)
            ],
        )

    return httpx.MockTransport(handler)


def test_cpsc_backfill_by_year_then_resume(db):
    calls: list[int] = []
    client = httpx.Client(transport=cpsc_transport(calls))
    today = date(2026, 12, 13)
    res = backfill(
        db, RecallSource.cpsc, since_year=2024, today=today, client=client, progress=lambda _: None
    )
    assert calls == [2024, 2025, 2026]
    assert (res.windows, res.new, res.failed) == (3, 6, [])
    assert db.scalar(select(func.count()).select_from(Recall)) == 6
    assert db.scalar(select(func.count()).select_from(IngestionRun)) == 3

    # Second run: finished past years are skipped, the current (open) year is pulled again.
    calls.clear()
    res = backfill(
        db, RecallSource.cpsc, since_year=2024, today=today, client=client, progress=lambda _: None
    )
    assert calls == [2026]
    assert (res.skipped, res.new) == (2, 0)


def test_failed_year_is_reported_and_retried_next_time(db, monkeypatch):
    monkeypatch.setattr("recall_radar.sources.base.time.sleep", lambda _: None)
    calls: list[int] = []
    today = date(2025, 12, 31)
    bad = httpx.Client(transport=cpsc_transport(calls, fail_years={2024}))
    res = backfill(
        db, RecallSource.cpsc, since_year=2024, today=today, client=bad, progress=lambda _: None
    )
    assert len(res.failed) == 1 and res.failed[0].startswith("2024")
    assert res.new == 2  # 2025 still loaded

    calls.clear()
    good = httpx.Client(transport=cpsc_transport(calls))
    res = backfill(
        db, RecallSource.cpsc, since_year=2024, today=today, client=good, progress=lambda _: None
    )
    assert calls == [2024, 2025]  # 2025 ended today, so it's still "open"
    assert res.failed == [] and res.new == 2


def test_get_with_retry_backs_off_then_succeeds():
    responses = iter([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(503),
                      httpx.Response(200, json={"ok": True})])  # fmt: skip
    client = httpx.Client(transport=httpx.MockTransport(lambda r: next(responses)))
    slept: list[float] = []
    resp = get_with_retry(client, "https://example.test/x", sleep=slept.append)
    assert resp.json() == {"ok": True}
    assert slept == [3, 2]  # honoured Retry-After, then exponential


def test_get_with_retry_gives_up_and_returns_last_error():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(502)))
    resp = get_with_retry(client, "https://example.test/x", attempts=3, sleep=lambda _: None)
    assert resp.status_code == 502


def fda_transport(totals: dict[tuple[str, str], int], calls: list):
    """openFDA stand-in: `totals` maps (start, end) windows to a record count."""
    template = load_fixture("fda_H-0016-2027.json")

    def handler(request: httpx.Request) -> httpx.Response:
        start, end = re.findall(r"\d{8}", request.url.params["search"])
        skip, limit = int(request.url.params["skip"]), int(request.url.params["limit"])
        calls.append((start, end, skip))
        total = totals.get((start, end), 0)
        if total == 0:
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
        if skip > openfda.MAX_SKIP:
            return httpx.Response(400)
        n = max(0, min(limit, total - skip))
        results = [template | {"recall_number": f"H-{start}-{skip + i}"} for i in range(n)]
        return httpx.Response(200, json={"meta": {"results": {"total": total}}, "results": results})

    return httpx.MockTransport(handler)


def test_openfda_pages_to_the_end():
    calls: list = []
    client = httpx.Client(transport=fda_transport({("20250101", "20251231"): 2500}, calls))
    rows = openfda.fetch_window("food", date(2025, 1, 1), date(2025, 12, 31), client=client)
    assert len(rows) == 2500
    assert [c[2] for c in calls] == [0, 1000, 2000]


def test_openfda_splits_windows_too_big_to_page():
    calls: list = []
    totals = {
        ("20250101", "20251231"): 30_000,  # over the skip limit: must split
        ("20250101", "20250702"): 1_500,
        ("20250703", "20251231"): 1_200,
    }
    client = httpx.Client(transport=fda_transport(totals, calls))
    rows = openfda.fetch_window("device", date(2025, 1, 1), date(2025, 12, 31), client=client)
    assert len(rows) == 2_700
    assert all(skip <= openfda.MAX_SKIP for _, _, skip in calls)


def test_openfda_empty_window_is_not_an_error():
    client = httpx.Client(transport=fda_transport({}, []))
    assert openfda.fetch_window("drug", date(2003, 1, 1), date(2003, 12, 31), client=client) == []


def test_fda_ingest_covers_all_three_endpoints(db):
    from recall_radar.ingest.run import ingest

    seen: list[str] = []
    template = load_fixture("fda_H-0016-2027.json")

    def handler(request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.split("/")[1]
        seen.append(endpoint)
        rec = template | {"recall_number": f"{endpoint}-1"}
        return httpx.Response(200, json={"meta": {"results": {"total": 1}}, "results": [rec]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run = ingest(db, RecallSource.fda, date(2026, 1, 1), date(2026, 1, 31), client=client)
    assert seen == ["food", "drug", "device"]
    assert (run.fetched, run.new_recalls, run.errors) == (3, 3, 0)


def test_nhtsa_ingest_downloads_the_bulk_file(db, tmp_path):
    import io
    import zipfile

    from test_nhtsa_flat import line

    from recall_radar.ingest.run import ingest

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("FLAT_RCL_POST_2010.txt", line() + line(YEARTXT="2022"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("FLAT_RCL_POST_2010.zip")
        return httpx.Response(200, content=buf.getvalue())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run = ingest(db, RecallSource.nhtsa, date(2023, 1, 1), date(2026, 12, 13), client=client)
    assert (run.fetched, run.new_recalls, run.errors) == (2, 1, 0)


def test_ingest_task_reports_counts(db, monkeypatch):
    from recall_radar.workers import tasks

    calls = []

    def fake_ingest(db, source, start, end):
        calls.append((source, (end - start).days))
        return IngestionRun(source=source, fetched=5, new_recalls=2, updated_recalls=1, errors=0)

    monkeypatch.setattr(tasks, "ingest", fake_ingest)
    out = tasks.ingest_source.run("cpsc", days=3)
    assert out == {"source": "cpsc", "fetched": 5, "new": 2, "updated": 1, "errors": 0}
    assert calls == [(RecallSource.cpsc, 3)]
