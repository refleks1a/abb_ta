# Session log

Read the newest dated entry when resuming work. At the end of a session, add a handoff above the previous one using the template below. Link any lasting design change to the [decision log](./DECISION_LOG.md) and update the [roadmap](./ROADMAP.md) when a milestone passes its acceptance check.

## 2026-12-20 — Day 1 passed; scraper built and the first full crawl done

- **Resume here.** Start Day 2.
  1. Re-run the full crawl with today's fixes: `uv run abb-scrape --out data/exports/abb-<date>.json`, about 19 minutes. Freeze it for evaluation and record its SHA-256.
  2. Decide what the browser stores. The export is about 10.6 M characters against localStorage's roughly 5 M. Measure the real quota in Chrome, then choose between lossless compression and a subset.
  3. Then build upload, chunking and embeddings.
  4. Add `OPENAI_API_KEY` to `.env` and run `uv run --env-file .env python scripts/check_openai.py`.
- **Work completed.**
  - **Day 1 stack:** uv workspace; API and RAG services with health checks, migrations and per-service database roles; typed contracts; React status page with generated types; Compose; CI; Makefile; README.
  - **Site inspection:** done in Chrome. Seeded `eval/cases/seed.jsonl` with 4 cases.
  - **Scraper (`scraper/src/abb_scraper/`):**
    - `flight.py`: decodes the RSC payload, resolves row references and matches the page entry by `url`, then by `slug`.
    - `cms.py`: maps CMS components to blocks by the shape of their data.
    - `text.py`: rich text, tables with merged cells expanded, linked documents.
    - `page.py`: CMS first, HTML fallback, content hash.
    - `crawl.py`: sitemap, robots rules with wildcards, browser-like headers, retries, a complete report, deduplication.
    - `cli.py`: the `abb-scrape` command.
    - 16 scraper tests, using two gzipped real pages as fixtures.
  - **Export contract:** added `TermsBlock`, `SourceRef`, page `extraction`, `breadcrumb` and `published_on`, and `UrlReport.detail`. The export carries a `CrawlSummary`; the per-URL `CrawlReport` is a separate file.
- **Decisions.** Seven entries dated 2026-12-20 in the [decision log](./DECISION_LOG.md):
  - service roles;
  - contracts and type generation;
  - extracting from the CMS payload;
  - language versions differ;
  - crawl scope;
  - browser-like headers (chosen by the user);
  - empty entries and deduplication;
  - first full crawl.
- **Results.**
  - **Day 1 acceptance: passed** and ticked in the roadmap.
  - **Full crawl:** 3,550 pages extracted and 0 failed out of 7,424 URLs; 3,539 through the CMS path and 11 through the fallback.
  - **Size:** 12.4 MiB JSON, 2.6 MiB gzipped. News is 45%, campaigns 16%, help pages 14%.
  - **Checks:** `make check` passes, and all 31 tests pass, 3 of them integration tests.
- **Failures and recovery.**
  - **Trial crawl:** empty CMS entries fell back to page chrome and produced false duplicates. Fixed by treating entries as authoritative.
  - **Crawl report size:** the per-URL report inflated the export by about 1.1 MB. Moved it to a separate file.
  - **Full crawl:** 11 English and Russian pages missed their entry because of slug typos, and HTML comments leaked React and Word markers. Fixed, and re-checked on the 12 affected pages, which now give 12 CMS pages with no junk. The current export predates these fixes; regenerate it before freezing.
- **Open items.**
  - localStorage strategy (Day 2).
  - OpenAI access is unverified.
  - Tariff PDFs (20 linked documents) are recorded but their text is not extracted yet.
  - Branch and ATM lists load at runtime, so they are not in the export.
  - Some `/ru/` pages are untranslated Azerbaijani.
  - Nothing is committed yet.

## 2026-12-17 — Planning complete, ready for Day 1

**Resume here.** Inspect two real ABB card pages and their linked tariff information. Capture one fee with its product, unit, condition, and source location. Use this example to check whether the scraper preserves enough context for a correct citation. Then bring up the local stack and pass a request between the two services. [Day 1 milestone](./ROADMAP.md#day-1--inspect-the-source-and-establish-the-development-environment)

**Work completed.** Reviewed the [ABB assignment](./ABB_DS_SW_CASE_STUDY.docx) and the role requirements. Wrote the [architecture record](./ARCHITECTURE.md), seeded the decision log with five initial choices and their planned checks, and set a seven-day roadmap. The first end-to-end demo is targeted for Day 3: upload a real export, ask a question, inspect its source, and see the interaction in a chart.

**Decisions to carry forward.**

- Build a React/TypeScript frontend and two async FastAPI services. Use PostgreSQL with pgvector for passages, embeddings, and lexical search. Store interaction history in a separate schema.
- Keep browser upload and local persistence as the assignment requires. Add a background refresh through the same indexing pipeline and pin each conversation to a ready snapshot.
- Stream grounded answers with saved source passages. Resolve follow-ups from conversation context and retrieve evidence separately for each product in two-card comparisons.
- Compare dense, hybrid, and reranked retrieval on a frozen corpus. Use Git for labeled cases, Langfuse for experiment runs, OpenTelemetry for traces, and Prometheus for metrics. Target Docker Compose locally and Cloud Run with Cloud SQL for the reviewer demo.

**Verification and failures.** The planning documents are present in the workspace. Implementation, tests, crawls, deployments, and evaluation runs are pending. This session produced no runtime results or observed implementation failures.

**Open questions.** Establish crawl coverage and measure whether the real export fits browser storage. Select the generation model and use evaluation results to settle chunk sizes, Azerbaijani lexical search settings, and the reranker default. The architecture record lists the evidence needed for each choice.

## Handoff template

### YYYY-MM-DD — Milestone or outcome

- **Resume here.** Give the first concrete action, its starting file or command, and the observable result that would complete it.
- **Work completed.** List changed files, commits if available, and roadmap checks completed. Identify any partial work.
- **Decisions.** Summarize new or revised choices and link the corresponding decision entries.
- **Results.** Record checks run and observed outcomes. Link a test, trace, experiment, or artifact that demonstrates what worked.
- **Failures and recovery.** Record the symptom, what was tried, and whether the issue was resolved. Distinguish a confirmed cause from a hypothesis.
- **Open items.** Carry forward blockers, pending checks, and any input needed for the next step.
