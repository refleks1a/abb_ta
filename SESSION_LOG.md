# Session log

Read the newest dated entry when resuming work. At the end of a session, add a handoff above the previous one using the template below. Link any lasting design change to the [decision log](./DECISION_LOG.md) and update the [roadmap](./ROADMAP.md) when a milestone passes its acceptance check.

## 2026-12-20 — Day 1 passed; scraper covers runtime data, PDFs, and branches and ATMs

- **Resume here.** Start Day 2.
  1. Get the user's decision on the investor and regulatory archive (547 PDFs, about 373 MB) and on OCR for 16 scanned PDFs.
  2. Re-run the full crawl, about 25 minutes, with cached PDFs. Freeze it for evaluation and record its SHA-256.
  3. Store the dataset in localStorage compressed. The export is 16.7 M characters; packed gzip is about 2.1 M. Measure the real quota in Chrome first.
  4. Build upload, chunking and embeddings.
  5. Add `OPENAI_API_KEY` to `.env` and run `scripts/check_openai.py`.
- **Work completed.**
  - **Day 1 stack:** services, database roles, contracts, frontend status page, Compose, CI.
  - **Scraper:**
    - CMS payload extraction with entry matching by `url` and by `slug`;
    - **runtime sources** (`runtime.py`, `widgets.py`): server actions and the JSON gateway, rendered where each page shows them;
    - **service points** (`service_points.py`): branches, departments, ATMs, payment terminals, offices abroad;
    - **documents** (`documents.py`): PDFs extracted with pdfplumber, downloads cached;
    - the census of components that yield no text.
  - **Export:** schema version 2.
  - **Tests:** 48 unit tests and 3 integration tests.
  - **Repository:** created and pushed to `github.com/refleks1a/abb_ta` (private), in four commits so far.
- **Decisions.** See the [decision log](./DECISION_LOG.md), entries dated 2026-12-20: runtime data and service points; linked PDFs and the archive scope; the second full crawl.
- **Results.**
  - **Second full crawl:** 3,558 pages, 159 documents, 3,894 service points with coordinates; 182 runtime requests with no failures.
  - **Size:** 18.6 MiB, 4.0 MiB gzipped.
  - **Census:** two explained items.
  - **Day 1 acceptance:** passed.
- **Failures and recovery.**
  - The first full crawl missed 11 English and Russian entries (slug typos) and leaked HTML comments. Fixed.
  - The census exposed dropped HTML tables, untitled fee records and documents nested in tabs. Fixed and re-crawled.
  - The landing-page renderer recursed into itself. Fixed before any crawl.
- **Open items.**
  - The archive and OCR scope (user decision).
  - The localStorage strategy.
  - OpenAI access is unverified.
  - Superseded standard-terms PDFs should rank below the current one.
  - The current export has a few duplicate PDFs, which the next crawl removes.
  - Mortgage construction partners exist only as logos.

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
