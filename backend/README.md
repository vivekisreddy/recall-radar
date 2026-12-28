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
| `api/routes/*.py` | One router per area (`auth`, `items`, `matches`, `recalls`, next: `scans`) |
| `core/security.py` | Argon2 password hashing, JWT create/verify |

Adding a protected endpoint is one parameter:

```python
@router.get("/items")
def list_items(user: CurrentUser, db: DbSession): ...
```

**Auth is a stub:** sign up, sign in, `/me`. Not yet: refresh tokens, email verification, password reset, login rate limiting.

## How a recall flows in

1. `sources/<agency>.py` fetches raw JSON and maps it to a `NormalizedRecall`.
2. `ingest/upsert.py` writes it idempotently (keyed on `source` + `source_id`). A changed payload clears `extracted_at` so it gets re-extracted.
3. `ingest/run.py` wraps a pull in an `ingestion_runs` row (fetched / new / updated / errors).
4. `recall-radar extract` (or the `extract_recall_fields` task) has Claude fill `recall_products` (model, UPC, lots, dates) from the free text. Needs `ANTHROPIC_API_KEY`; `EXTRACTION_MODEL` picks the model.
5. After an ingest changes anything, the `ingest_source` task queues `rematch_inventory` and, when `ANTHROPIC_API_KEY` is set, `extract_recall_fields` (which queues another rematch). Beat also runs extraction daily; without a key it skips itself.
6. `matching.py` matches every item to recalls by UPC, model number or vehicle and upserts `matches` (`recall-radar match` runs it by hand). A match the user dismissed or resolved keeps its status, even when a recall is re-extracted (`matches.recall_product_id` is set to null, not cascaded, when a product row is replaced).
7. `send_alerts` (queued when a rematch finds something new, and hourly by beat) emails each user once per active match, never for openFDA recalls. Set `SMTP_HOST` (and `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_STARTTLS`) to send real mail, and `APP_URL` for the links in it. Without `SMTP_HOST` the message is written to the log instead (`recall-radar alerts` runs it by hand).

## Changing the schema

Edit `models/`, then `uv run alembic revision --autogenerate -m "what changed"`, read the generated file, and commit both. CI runs `alembic check` to catch models and migrations drifting apart.
