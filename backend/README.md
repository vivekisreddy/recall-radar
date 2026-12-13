# Recall Radar · backend

FastAPI API, Celery workers and the recall data pipeline, in one Python package (`src/recall_radar`).

```bash
uv sync                                    # install
uv run alembic upgrade head                # migrate
uv run recall-radar seed ../research/api-exploration/data/samples
uv run uvicorn recall_radar.api.main:app --reload
DATABASE_URL=postgresql+psycopg://recall:recall@localhost:5432/recall_radar_test uv run pytest
```

Settings come from environment variables or the repo-root `.env` (see `../.env.example`).

## How the API fits together

| File | Job |
|---|---|
| `api/main.py` | Builds the app: middleware, error handlers, one `/api/v1` router |
| `api/middleware.py` | Request ID on every request + one JSON access-log line |
| `api/errors.py` | One error shape; routes `raise ApiError(404, "recall_not_found", "...")` |
| `api/deps.py` | What a route can ask for: `DbSession`, `CurrentUser` (login required), `OptionalUser` |
| `api/routes/*.py` | One router per area (`auth`, `recalls`, next: `items`, `scans`) |
| `core/security.py` | Argon2 password hashing, JWT create/verify |

Adding a protected endpoint is one parameter:

```python
@router.get("/items")
def list_items(user: CurrentUser, db: DbSession): ...
```

**Auth is a stub:** sign up, sign in, `/me`. Not yet: refresh tokens, email verification, password reset, login rate limiting.

## How a recall flows in

1. `sources/<agency>.py` fetches raw data and maps it to a `NormalizedRecall`. CPSC and openFDA come from their JSON APIs; NHTSA comes from its bulk file (`sources/nhtsa_flat.py`), which is already structured: vehicles and child seats/tires/equipment arrive as rows, so NHTSA recalls are marked structured on arrival.
2. `ingest/upsert.py` writes them idempotently in chunks of 500 (keyed on `source` + `source_id`). A changed payload clears `extracted_at` so it gets re-extracted.
3. `ingest/run.py` wraps a pull in an `ingestion_runs` row (window, fetched / new / updated / errors). `ingest/backfill.py` runs it once per year of history and skips years that already loaded.
4. `extract/` turns CPSC and FDA free text into `recall_products` rows: Claude with a strict JSON schema (structured outputs), or the free regex baseline. `extract/grounding.py` drops any model number, UPC or lot that isn't literally in the notice, so the model can't invent a match.
5. Celery beat runs it daily: CPSC 06:00, FDA 06:15, NHTSA 06:30, extraction 07:00 UTC.

## Measuring extraction

`evals/golden/extraction-v1.jsonl` is 39 real notices (20 CPSC, 19 FDA) with hand-labeled model numbers, UPCs and lots. `recall-radar eval` scores an extractor on it: precision, recall and F1 per identifier type, after the same normalization the matcher uses. The labels are tested too: every label must appear in its notice.

```bash
uv run recall-radar eval --extractor regex            # free baseline
uv run recall-radar eval --extractor claude --save    # needs ANTHROPIC_API_KEY; saves to eval_runs
```

Baseline (regex-v1, 2026-12-13): precision 0.98, recall 0.50, F1 0.66. It rarely invents identifiers but misses half of them: unlabeled item tables, serial lists, lot lists without a "Lot" in front. That's the gap the LLM has to close without giving up precision.

## Tests

```bash
DATABASE_URL=postgresql+psycopg://recall:recall@localhost:5432/recall_radar_test uv run pytest --cov
```

Every test runs against a real Postgres with the real migrations. No test touches the network: agency APIs are faked with `httpx.MockTransport`, and Claude with fake SDK objects.

| File | Covers |
|---|---|
| `test_normalizers.py` | All 60 saved API samples map cleanly; severity, dates, identifier normalization |
| `test_nhtsa_flat.py` | Bulk file layout check, grouping by campaign, seats/tires as products, date filter, zip + cp1252 |
| `test_backfill.py` | Yearly windows, resume, failed-year retry, HTTP backoff, openFDA's 25K paging limit |
| `test_extract.py` | Strict schema, grounding guard, regex baseline, product rows, Claude + Message Batches clients |
| `test_eval.py` | Golden labels are grounded, scorer math, oracle scores 1.0, baseline doesn't regress |
| `test_api.py`, `test_auth.py`, `test_middleware.py` | Endpoints, auth, error shape, request IDs |
| `test_cli.py` | seed → extract → stats → eval, end to end |

## Changing the schema

Edit `models/`, then `uv run alembic revision --autogenerate -m "what changed"`, read the generated file, and commit both. CI runs `alembic check` to catch models and migrations drifting apart.
