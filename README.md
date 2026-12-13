# Recall Radar

[![CI](https://github.com/vivekisreddy/recall-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/vivekisreddy/recall-radar/actions/workflows/ci.yml)

**Snap a photo of anything you own. Find out if it's been recalled. Get alerted if it ever is.**

US agencies issue thousands of safety recalls a year: car seats, space heaters, cribs, food, medication, vehicles. The data is public, but it sits on government sites nobody checks, written in prose and keyed on model and lot numbers nobody remembers. Only about [6% of consumers](https://consumerfed.org/news/cfa-news-updates/cfanews-update-september-19-2018/) act on a typical product recall. The gap isn't information. It's delivery.

Recall Radar reads the model, lot and UPC off a product label with OCR and an LLM, matches them against every federal recall, and keeps re-checking your saved items every day.

> **Status:** structuring phase. The skeleton below runs end to end with real recall data; photo scanning, matching and alerts come next ([roadmap](#roadmap)).

## Architecture

```mermaid
flowchart LR
  WEB["Next.js PWA<br/>web/"] -->|HTTPS JSON| API["FastAPI<br/>backend/"]
  API --> DB[("Postgres 16<br/>pgvector + pg_trgm")]
  API --> Q["Redis"]
  Q --> W["Celery workers<br/>+ beat schedule"]
  W --> DB
  W --> CPSC["CPSC API"]
  W --> FDA["openFDA API"]
  W --> NHTSA["NHTSA API / bulk file"]
```

| Layer | Tech |
|---|---|
| Frontend | Next.js 16 (App Router, Cache Components), TypeScript, Tailwind CSS 4, shadcn/ui conventions |
| API | FastAPI, Pydantic v2, SQLAlchemy 2, Alembic |
| Data | Postgres 16 + pgvector (embeddings) + pg_trgm (fuzzy model-number match) |
| Jobs | Celery + Redis, daily ingestion via Celery beat |
| Tooling | uv, ruff, pytest against real Postgres, Docker Compose, GitHub Actions |

## Quick start

Requires Docker.

```bash
cp .env.example .env
make up      # db, redis, api, worker, beat, web
make seed    # load 60 real sample recalls (CPSC, FDA, NHTSA)
```

Open http://localhost:3000 for the app and http://localhost:8000/docs for the interactive API docs.

### Developing locally

Run Postgres and Redis in Docker, and the code on your machine with hot reload. Needs [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
make services install migrate seed-local
make api     # terminal 1: http://localhost:8000
make web     # terminal 2: http://localhost:3000
make test    # backend tests against a real Postgres
make lint    # ruff + eslint + tsc
```

`make help` lists every command.

### Loading the real data (Structuring gate: 20K+ structured recalls)

On Windows without `make`, from the repo root in PowerShell:

```powershell
docker compose up -d --build
docker compose exec api recall-radar backfill nhtsa      # every NHTSA campaign since 2010 (structured as-is)
docker compose exec api recall-radar backfill cpsc       # CPSC history, one year per request
docker compose exec api recall-radar backfill fda        # openFDA food/drug/device, by year
docker compose exec api recall-radar extract --dry-run   # how many to extract, estimated cost
docker compose exec api recall-radar extract --extractor regex                # free pass, FDA first
docker compose exec api recall-radar extract --source cpsc --batch submit     # Claude, half price
docker compose exec api recall-radar extract --batch collect <batch id>       # when it's done
docker compose exec api recall-radar stats               # PASS when 20,000+ are structured
```

Backfills are safe to re-run: finished years are skipped and upserts never duplicate. Claude needs `ANTHROPIC_API_KEY` in `.env` (your own key; never commit it).

## API

Interactive docs at http://localhost:8000/docs (click **Authorize** to sign in and try protected routes).

| Method | Path | Auth | What it does |
|---|---|---|---|
| GET | `/healthz` | — | Liveness + database check |
| POST | `/api/v1/auth/signup` | — | Create an account, returns a token |
| POST | `/api/v1/auth/token` | — | Sign in (OAuth2 form: `username` = email, `password`) |
| GET | `/api/v1/auth/me` | Bearer | The signed-in user |
| GET | `/api/v1/recalls` | — | Newest recalls, `?source=cpsc\|fda\|nhtsa&limit&offset` |
| GET | `/api/v1/recalls/stats` | — | Recall counts by agency |
| GET | `/api/v1/recalls/{id}` | — | One recall with its products and vehicles |

Every error has one shape, with a stable code to branch on and the request ID from the `X-Request-ID` header:

```json
{"error": {"code": "email_taken", "message": "An account with this email already exists", "request_id": "7135a3c1…"}}
```

## Project layout

```
backend/                 Python: API, workers, data pipeline (one package, shared models)
  src/recall_radar/
    api/                 FastAPI app: routes, schemas, deps (DbSession, CurrentUser), errors, middleware
    models/              SQLAlchemy models (recalls, products, vehicles, users, items, matches...)
    sources/             One module per agency: fetch + map raw payload -> NormalizedRecall
    ingest/              Idempotent upserts, ingestion runs, sample loader
    workers/             Celery app, schedule and tasks
    core/                Identifier normalisers (model numbers, UPCs), password hashing + tokens
  alembic/               Database migrations
  tests/                 pytest, using real payloads as fixtures
web/                     Next.js PWA
  src/app/               Pages: home, recalls, recall detail, scan, inventory
  src/lib/api.ts         Typed, server-only client for the backend
research/api-exploration Notebooks + 60 saved payloads from exploring the three agency APIs
docs/decisions.md        Architecture decisions and why
```

## Data sources

| Agency | Covers | Endpoint |
|---|---|---|
| [CPSC](https://www.cpsc.gov/Recalls/CPSC-Recalls-Application-Program-Interface-API-Information) | Consumer products: baby gear, toys, appliances, furniture | `saferproducts.gov/RestWebServices/Recall` |
| [openFDA](https://open.fda.gov/apis/food/enforcement/) | Food, drugs, medical devices | `api.fda.gov/{food,drug,device}/enforcement.json` |
| [NHTSA](https://www.nhtsa.gov/nhtsa-datasets-and-apis) | Vehicles, tires, child car seats | Bulk file `FLAT_RCL_POST_2010.zip` ([dictionary](https://static.nhtsa.gov/odi/ffdd/rcl/RCL.txt)) |

The [API exploration](research/api-exploration/README.md) found that identifiers mostly live in free text: CPSC's `Model` field was empty in all 93 recalls checked. That finding shapes the whole pipeline. See [docs/decisions.md](docs/decisions.md).

## Roadmap

| Phase | Dates | Focus | Status |
|---|---|---|---|
| Planning | Oct 12 – 18 | Scope, API exploration, stack decisions | ✅ |
| Structuring | Oct 19 – Nov 1 | Repo, schema, API + web skeletons, CI, ingestion, extraction, eval | 🚧 code done; gate needs a real backfill |
| Implementation | Nov 2 – Dec 13 | LLM extraction, search, inventory, photo scan, hybrid matching, alerts | |
| Testing | Dec 14 – 27 | Golden dataset, eval harness, hardening, beta | |
| Deploying | Dec 28 – Jan 3 | Production deploy, monitoring, write-up | |

## License

[MIT](LICENSE)
