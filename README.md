# ABB Bank assistant

A web app that answers questions about ABB Bank using text scraped from its official
website. The chat answers only from the uploaded data and cites the saved source
passages. Every question and answer is stored with timestamps and shown in charts.

> **Status:** Day 1 complete; Day 2 under way. The services, database, contracts, CI and
> scraper are in place, and a full crawl has run. Ingestion and chat follow the
> [roadmap](./ROADMAP.md).

## How it fits together

```text
browser ──► api (FastAPI, serves the React build) ──HTTP/JSON──► rag (FastAPI, private)
               │                                                   │
               └──── PostgreSQL 17 + pgvector: schema `app` ─────── schema `rag`
```

| Path | What it is |
|---|---|
| `scraper/` | Crawler that exports ABB pages as structured JSON |
| `services/api/` | Application API: conversations, messages, analytics, browser endpoints |
| `services/rag/` | RAG service: snapshots, passages, embeddings, retrieval, generation |
| `packages/contracts/` | Pydantic models for every JSON payload that crosses a process boundary |
| `frontend/` | React + TypeScript (Vite). API types are generated from the OpenAPI schema |
| `db/init/` | One-time database setup: per-service roles and schemas, pgvector, test DB |
| `eval/` | Labeled retrieval cases (from Day 4) |

Each service connects with its own database role and owns one schema. Neither can read
the other's tables, so all data passes over the JSON API. Design rationale:
[ARCHITECTURE.md](./ARCHITECTURE.md). Choices and lessons: [DECISION_LOG.md](./DECISION_LOG.md).

## Run it

Requires Docker. Optional: copy `.env.example` to `.env` and set `OPENAI_API_KEY`.

```bash
docker compose up -d --build --wait     # or: make up
open http://127.0.0.1:8000              # status page: service checks and snapshots
curl http://127.0.0.1:8000/readyz       # api → database, api → rag → database
```

The database is published on `127.0.0.1:5433` so it doesn't clash with a local
Postgres on 5432. The RAG service has no host port. As on Cloud Run, only the API can
reach it.

## Scrape abb-bank.az

```bash
uv run abb-scrape --out data/exports/abb.json                       # whole sitemap, ~20 min
uv run abb-scrape --out data/exports/trial.json --languages az --limit 40
uv run abb-scrape --out data/exports/one.json --url https://abb-bank.az/ferdi/kartlar/kredit-kartlari/tamkart-visa-classic
```

The scraper writes two files:

- **The export** (`abb.json`): pages as typed blocks (headings, paragraphs, lists, tables, label/value tariff rows, FAQ pairs), each with its source CMS component, plus a crawl summary. This is the file you upload in the app.
- **The report** (`abb.report.json`): one entry for every URL in the sitemap, saying whether it was extracted, skipped (and why) or failed (with the HTTP status).

How it works, in brief:

- **Source of text:** the site is rendered by Next.js from a headless CMS. Tariff tabs and FAQ answers exist only in the page's embedded React Server Components payload, so the scraper reads the CMS data there. It falls back to the visible HTML only when a page has no CMS entry.
- **Requests:** the site rejects non-browser clients with 403, so requests carry browser-like headers. Concurrency and delays stay low, `robots.txt` is honoured, and procurement tender notices are skipped as out of scope.

Rationale: [DECISION_LOG.md](./DECISION_LOG.md).

## Develop

Requires [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
uv sync                                  # Python workspace (all packages + dev tools)
make check                               # ruff format/lint + mypy --strict
docker compose up -d --wait db && make test   # unit + integration tests (uses abb_test DB)

cd frontend && npm install && npm run dev     # Vite on :5173, proxies /api to :8000
```

After you change an API response model, run `make types` to regenerate
`services/api/openapi.json` and `frontend/src/api/schema.d.ts`. CI fails if the
committed copies are out of date.

To confirm OpenAI access: `uv run --env-file .env python scripts/check_openai.py`.
