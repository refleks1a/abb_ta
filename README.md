# ABB Bank assistant

A web app that answers questions about ABB Bank using text scraped from its official
website. The chat answers only from the uploaded data and cites the saved source
passages. Every question and answer is stored with timestamps and shown in charts.

> **Status:** complete. An export of the site is uploaded in the browser, kept in local storage
> and indexed. The chat answers from it with checked citations, using hybrid search across the
> Azerbaijani, English and Russian pages, behind three guardrails, and every question is charted
> and listed. Follow-ups are understood, cards can be compared side by side, and branches and ATMs
> are found by area or by the user's shared location. The data can be refreshed from ABB's site.
> Accounts with guest mode are optional. How good the answers are, and where they fail:
> [results and known limits](#results-and-known-limits).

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
| `eval/` | Labeled questions and conversations, and the recorded results of every comparison |
| `scripts/` | The programs that run those evaluations, and small checks |
| `data/` | An export of the site from 20 December 2026, ready to upload |
| `deploy/` | Optional scripts for Google Cloud; the app is meant to run with Docker Compose |

Each service connects with its own database role and owns one schema. Neither can read
the other's tables, so all data passes over the JSON API. Design rationale:
[ARCHITECTURE.md](./ARCHITECTURE.md). Choices and lessons: [DECISION_LOG.md](./DECISION_LOG.md).

## Run it

Requires Docker. Copy `.env.example` to `.env` and set `OPENAI_API_KEY`; without it the
stack runs, but uploads are refused because nothing can be embedded.

```bash
docker compose up -d --build --wait     # or: make up
open http://127.0.0.1:8000              # upload, chat, chart, search, service checks
curl http://127.0.0.1:8000/readyz       # api → database, api → rag → database
```

The repository holds an export of the site from 20 December 2026, so nothing has to be collected
first: choose `data/abb-2026-12-20.json.gz` in the page.

In the page, **Upload dataset** takes this file, or a newer scraper export (see below). The browser keeps a
compressed copy in local storage and the server indexes it. A full index of the
19 MiB export takes about 5 minutes and costs about $0.09 in embeddings. Uploading it again
reuses the earlier vectors, so only new or changed passages are embedded.

Once a snapshot is ready, **Ask** answers questions from it alone, citing the saved passages.
Search combines keyword and embedding matches in every language, so an English question
still finds a fact that only the Azerbaijani page states, and the answer says so.
Follow-ups work ("and its interest rate?"): the last three turns go with each question. When
the answer model needs more, it can search again, list the bank's cards, compare cards, or
ask which product you mean, with buttons to answer. **Compare** puts two cards side by side,
as does asking for it; a value the data does not state shows as "Not found in the uploaded
data". 
Ask where a branch, ATM or payment terminal is, by district, town, metro station or landmark
("Xırdalanda cash-in bankomat haradadır?"), or for the nearest one: the page then offers
**Share my location**. The reply lists the five nearest with straight-line distances, hours and
features, straight from the bank's list. A shared location is used for that one question. It is
not stored, logged or sent to OpenAI, and neither is the list it produced.

**Refresh from ABB** collects the bank's site again in the background, which takes from 25
minutes to over an hour. The data in use stays until the new data is indexed. Then the page
offers it for new chats, and earlier conversations keep the data they were answered from. A
crawl that fails, or that comes back with much less than before, changes nothing.

A citation opens the passage as it was collected. **Stop** ends an answer, which is then
recorded as interrupted. **Interactions** charts every question by outcome, and
**Recent questions** lists them with their answers, filtered by outcome. Answers use
`gpt-6-luna` by default; set `RAG_ANSWER_MODEL` in `.env` to change it. Each answer costs
about $0.0004.

Three guardrails apply to every question:

- **Card numbers and IBANs** that pass their check digits are removed by the API before
  the question is stored or sent on, and the page says so.
- **Moderation:** OpenAI's free moderation model screens the question while it is being
  searched. A flagged question is declined without reaching the answer model.
  `RAG_MODERATION_MODEL` names the model; set it empty to turn screening off.
- **No source, no answer:** a reply that cites no passage is replaced by a fixed sentence
  in its language (Azerbaijani, English or Russian). The model's text is kept for review.

| Endpoint (api) | What it does |
|---|---|
| `POST /api/snapshots` | Upload an export (JSON, optionally `Content-Encoding: gzip`). 202 starts indexing; 200 means an identical snapshot already exists |
| `GET /api/snapshots/{id}` | Status and progress: `indexing`, `ready` or `failed`, passages embedded, error |
| `GET /api/snapshots` | All snapshots, newest first, and the default for new chats (the latest ready one) |
| `GET /api/snapshots/{id}/cards` | The personal cards the snapshot describes, named in `language` (`az`, `en`, `ru`) |
| `POST /api/search` | Passage search over a ready snapshot: `{"query": "…", "limit": 10, "mode": "hybrid"}`. `mode: "dense"` gives the embedding-only baseline |
| `POST /api/conversations` | Start a conversation pinned to a ready snapshot: `{"dataset_id": "…"}` |
| `POST /api/conversations/{id}/messages` | Ask `{"question": "…"}`, with `"compare": ["card id", "card id"]` to compare cards directly, or `"location": {"latitude": …, "longitude": …}` when the user shares it; the answer streams as server-sent events (`message`, `status`, `sources`, `delta`, `comparison` and `row` for a table, or `places` for branches and ATMs, then `done` or `error`). `message` carries the question as stored; `done` carries a `replacement` when a guardrail changed the reply |
| `GET /api/passages/{id}` | A cited passage as saved: text, page title, section, language, collection date, live URL |
| `GET /api/conversations`, `GET /api/conversations/{id}` | The caller's own conversations, latest first, and one of them in full |
| `GET /api/me`, `POST /api/me/claim` | Who the caller is; move a guest's conversations (`X-Guest-Id`) to the account that is signed in |
| `GET /api/config` | The page's public settings |
| `GET /api/snapshots/{id}/export` | The export a snapshot was made from, for a browser that does not have it |
| `POST /api/refresh`, `GET /api/refresh` | Collect the bank's site again in the background; its progress. Operators only |
| `GET /api/analytics/interactions` | Questions per `hour` or `day` in time zone `tz` over the last `days`, by outcome |
| `GET /api/messages` | Stored questions and answers, newest first: `limit` (1–100), `before` (the previous page's `next_before`), any number of `outcome` filters |

The brief asks for a Docker image and for microservices, so each service has its own image:
`api` (which also serves the React build), `rag`, and `refresh`, the worker that collects the
site. Compose starts them with Postgres
(`pgvector/pgvector:pg17`) in one command.

The database is published on `127.0.0.1:5433` so it doesn't clash with a local
Postgres on 5432. The RAG service has no host port. As on Cloud Run, only the API can
reach it from outside; the crawler's container calls it from within the network.

### Accounts (optional)

Without Firebase settings there are no accounts and everything is open, which suits a local
run. With the four `APP_FIREBASE_*` settings in `.env`:

- **Guests** use the app without signing in. A random ID in their browser owns their
  conversations, listed under **My conversations**.
- **Signing in**, with Google or email, moves the guest's conversations to the account, where
  any device can read them. Asking more needs the same dataset uploaded in that browser.
- **Operators**, listed in `APP_OPERATOR_IDS`, also see everyone's questions, the chart and the
  service sections, and are the only ones who can index a new export. Anyone can upload an
  export that is already indexed, and the page can fetch the current one for them.

To set it up: create a [Firebase](https://console.firebase.google.com) project; under
Authentication, turn on Google and Email/Password, and add `127.0.0.1` to the authorized
domains; register a web app and copy its config into `.env`. Then sign in, copy your account ID
from the menu into `APP_OPERATOR_IDS`, and run `docker compose up -d`.

The server checks each sign-in token against Google's public keys. It stores the account ID,
never an email or a name, and only a hash of a guest's ID.

### Traces and metrics (optional)

Set `OTEL_EXPORTER_OTLP_ENDPOINT` in `.env` to send traces to any OpenTelemetry receiver. One
trace follows a question through both services and shows how long each step took. Each stored
question keeps its trace ID. Both services also serve Prometheus metrics inside the Compose
network, on port 9100. Neither holds questions, answers, accounts or positions.

```bash
docker compose exec api python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:9100/metrics').read().decode())"
```

### Hosting (optional)

The app is meant to run with Docker Compose, as above. [deploy/](./deploy/README.md) has scripts
for Google Cloud Run with a Neon database. They were tested against stand-ins, not on the real
services.

## Scrape abb-bank.az

```bash
uv run abb-scrape --out data/exports/abb.json                       # whole site, 25 min or more
uv run abb-scrape --out data/exports/trial.json --languages az --limit 40
uv run abb-scrape --out data/exports/one.json --no-documents --url https://abb-bank.az/ferdi/kartlar/kredit-kartlari/tamkart-visa-classic
```

Options:

| Option | Effect |
|---|---|
| `--no-runtime` | Skip the data the browser loads at runtime: branches, ATMs, rates, cashback and so on. |
| `--no-documents` | Skip linked PDFs. |
| `--archive latest\|all\|none` | PDFs linked only from the report pages (reports, documents, investor relations, procurement reports). `latest` (default) extracts every undated document and the latest edition of each periodic report; `all` extracts all of them, about 650; `none` extracts none of them. |
| `--cache-dir` | Where downloaded PDFs are kept between runs. Default: `data/cache/documents`. |

The scraper writes two files:

- **The export** (`abb.json`), the file you upload in the app. It holds:
  - pages as typed blocks (headings, paragraphs, lists, tables, label/value tariff rows, FAQ pairs), each with its source CMS component;
  - linked PDFs as pages of their own;
  - branches, departments, ATMs, payment terminals and offices abroad as service points with coordinates;
  - a crawl summary.
- **The report** (`abb.report.json`) records an outcome for every sitemap URL, runtime request and linked document: extracted, skipped (with the reason) or failed (with the HTTP status). It also lists the pages of any CMS component that produced no text.

How it works, in brief:

- **Source of text:** the site is rendered by Next.js from a headless CMS. Tariff tabs and FAQ answers exist only in the page's embedded React Server Components payload, so the scraper reads the CMS data there. It falls back to the visible HTML only when a page has no CMS entry.
- **Runtime data:** branch and ATM lists, cashback categories, Faydalı Club partners, FaydaMax tiers, calculator and currency rates, and awards are not in any page. The browser fetches them from Next.js server actions and the site's JSON gateway. The scraper calls the same sources in each language and places the content where the page shows it.
- **Documents:** linked PDFs are extracted with pdfplumber, which keeps tables as rows and columns. Scanned PDFs, which have no text layer, are reported and skipped.
- **Requests:** the site rejects non-browser clients with 403, so requests carry browser-like headers. Concurrency and delays stay low, `robots.txt` is honoured, and procurement tender notices are skipped as out of scope.

Rationale: [DECISION_LOG.md](./DECISION_LOG.md).

## Develop

Requires [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
uv sync                                  # Python workspace (all packages + dev tools)
make check                               # ruff format/lint + mypy --strict
docker compose up -d --wait db && make test   # unit + integration tests (uses abb_test DB)

cd frontend && npm install && npm run dev     # Vite on :5173, proxies /api to :8000
make frontend-check                      # lint, types, tests (Vitest) and build
```

After you change an API response model, run `make types` to regenerate
`services/api/openapi.json` and `frontend/src/api/schema.d.ts`. CI fails if the
committed copies are out of date.

To confirm OpenAI access: `uv run --env-file .env python scripts/check_openai.py`.
To check retrieval on the labeled cases against the running stack:
`uv run python scripts/check_retrieval.py`.
To check the answers themselves with the real model (about $0.02 a run):
`uv run --env-file .env python scripts/check_answers.py`.
To compare search methods or answer models: `scripts/compare.py` ([eval/README.md](./eval/README.md)).

## Results and known limits

On 60 questions that nothing was tuned on, 83% of the answers had every expected fact, 7% were
wrong, and the rest were incomplete, gave two values or did not find the answer
([how this was measured](./eval/README.md)). First words appear after about 1.4 seconds, and
1,000 answers cost about $0.40.

- Where the bank's own pages disagree, the answer may give both values or the older one.
- News and past campaigns are part of the data, and can read like current offers.
- 18 scanned PDFs without a text layer are left out, as are 3,679 procurement tender notices, about
  half of the addresses in the sitemap. The crawl report lists each with its reason.
- Distances to branches and ATMs are straight lines.

The 60 questions were written by a model from passages picked by chance. Before them, 9 questions
written by hand and kept back until the end gave only 21 right answers of 45. Two of those labels
asked for more than the question did, and for three questions search ranked the right passage below
the eight that the model sees. That is why the larger set exists; the
[decision log](./DECISION_LOG.md) has the whole story.

[DEMO.md](./DEMO.md) is a script for showing the app.
