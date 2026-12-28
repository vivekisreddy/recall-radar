# Recall Radar

[![CI](https://github.com/vivekisreddy/recall-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/vivekisreddy/recall-radar/actions/workflows/ci.yml)

**Snap a photo of anything you own. Find out if it's been recalled. Get alerted if it ever is.**

US agencies issue thousands of safety recalls a year: car seats, space heaters, cribs, food, medication, vehicles. The data is public, but it sits on government sites nobody checks, written in prose and keyed on model and lot numbers nobody remembers. Only about [6% of consumers](https://consumerfed.org/news/cfa-news-updates/cfanews-update-september-19-2018/) act on a typical product recall. The gap isn't information. It's delivery.

Recall Radar reads the model, lot and UPC off a product label with OCR and an LLM, matches them against every federal recall, and keeps re-checking your saved items every day.

> **Status:** implementation phase. The extraction pipeline, NHTSA bulk load, recalls API, search, sign-in, inventory, matching (by UPC, model number or vehicle) and email alerts are built and tested, and CI is in place. Photo scan comes next ([roadmap](#roadmap)).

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

## API

Interactive docs at http://localhost:8000/docs (click **Authorize** to sign in and try protected routes).

| Method | Path | Auth | What it does |
|---|---|---|---|
| GET | `/healthz` | — | Liveness + database check |
| POST | `/api/v1/auth/signup` | — | Create an account, returns a token |
| POST | `/api/v1/auth/token` | — | Sign in (OAuth2 form: `username` = email, `password`) |
| GET | `/api/v1/auth/me` | Bearer | The signed-in user |
| GET | `/api/v1/items` | Bearer | Your items, `?limit&offset` |
| POST | `/api/v1/items` | Bearer | Add an item (brand, model, UPC or vehicle) |
| DELETE | `/api/v1/items/{id}` | Bearer | Delete one of your items |
| GET | `/api/v1/matches` | Bearer | Recalls that match your items, `?status=active\|dismissed\|resolved&limit&offset` |
| POST | `/api/v1/matches/{id}/dismiss` | Bearer | Hide a match |
| POST | `/api/v1/matches/{id}/undismiss` | Bearer | Bring a dismissed match back |
| GET | `/api/v1/recalls` | — | Newest recalls, `?q=` to search, `?source=cpsc\|fda\|nhtsa&limit&offset` |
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
    matching.py          Matches items to recalls and records why
    alerts.py            Emails users about new matches (logs them without SMTP)
    workers/             Celery app, schedule and tasks
    core/                Identifier normalisers (model numbers, UPCs), password hashing + tokens
  alembic/               Database migrations
  tests/                 pytest, using real payloads as fixtures
web/                     Next.js PWA
  src/app/               Pages: home, recalls, recall detail, scan, inventory, matches, sign-in, sign-up
  src/lib/api.ts         Typed, server-only client for the backend
research/api-exploration Notebooks + 60 saved payloads from exploring the three agency APIs
docs/decisions.md        Architecture decisions and why
```

## Data sources

| Agency | Covers | Endpoint |
|---|---|---|
| [CPSC](https://www.cpsc.gov/Recalls/CPSC-Recalls-Application-Program-Interface-API-Information) | Consumer products: baby gear, toys, appliances, furniture | `saferproducts.gov/RestWebServices/Recall` |
| [openFDA](https://open.fda.gov/apis/food/enforcement/) | Food, drugs, medical devices | `api.fda.gov/{food,drug,device}/enforcement.json` |
| [NHTSA](https://www.nhtsa.gov/nhtsa-datasets-and-apis) | Vehicles, tires, child car seats | `api.nhtsa.gov/recalls/*` + bulk files |

The [API exploration](research/api-exploration/README.md) found that identifiers mostly live in free text: CPSC's `Model` field was empty in all 93 recalls checked. That finding shapes the whole pipeline. See [docs/decisions.md](docs/decisions.md).

## Roadmap

| Phase | Dates | Focus | Status |
|---|---|---|---|
| Planning | Oct 12 – 18 | Scope, API exploration, stack decisions | ✅ |
| Structuring | Oct 19 – Nov 1 | Repo, schema, API + web skeletons, CI, ingestion | ✅ |
| Implementation | Nov 2 – Dec 13 | LLM extraction, search, inventory, photo scan, hybrid matching, alerts | 🚧 extraction pipeline, NHTSA bulk load, recalls API, search, sign-in, inventory, matching on identifiers and email alerts with tests done; next: photo scan, embedding-based matching, one email per user instead of per match |
| Testing | Dec 14 – 27 | Golden dataset, eval harness, hardening, beta | |
| Deploying | Dec 28 – Jan 3 | Production deploy, monitoring, write-up | |

## License

[MIT](LICENSE)
