# Decision and practice log

Use this log to track what we chose, what worked or failed in practice, and what changed as a result. The [architecture record](./ARCHITECTURE.md) describes the current design.

Append a dated entry when a decision changes or a test reveals a useful lesson. Link the earlier entry when revising a choice. Include the evidence available at the time, such as a requirement, test case, trace, or Langfuse run. If the change affects the design, update the architecture record too.

## 2026-12-17 — Initial design decisions

These entries record choices made before implementation. The checks in the last column are planned.

| Practice adopted | Practice to avoid in this project | Reason and planned check |
|---|---|---|
| Pin each chat to a ready snapshot. Publish a refresh after indexing succeeds. | Replacing the active passages while a crawl is running. | An interrupted refresh could leave a chat searching an incomplete corpus. Interrupt a refresh and reopen a citation from the prior snapshot. |
| Keep tariff values with their headers, units, and footnotes. Show the saved passage for each comparison cell. | Flattening a tariff table into disconnected numbers or presenting an unknown fee as zero. | A domestic ATM fee can be correct for one column and misleading in another. Check a labeled comparison with a missing foreign fee. |
| Start with PostgreSQL and pgvector for snapshot filtering, hybrid retrieval, and citation lookup. | Introducing a separate vector store solely because the job posting mentions FAISS. | A separate store would require coordinating vector IDs with passage records. Revisit after measuring retrieval latency and evidence coverage on the real corpus. |
| Compare dense, hybrid, and reranked retrieval against the same frozen dataset and questions. | Changing the chunker, prompt, and reranker together and crediting the reranker for the result. | A controlled comparison helps explain which change affected an answer. Save the configuration, per-case scores, and traces in Langfuse. |
| Measure time until the first answer text reaches the user. Record interrupted responses separately. | Treating a “Searching sources” event as the start of an answer or counting a partial stream as a success. | Check both a completed stream and a deliberately interrupted one against the recorded timings and completion status. |

## 2026-12-20 — Enforce the service boundary with database roles

- **Context and evidence** — The architecture separates application and RAG data into schemas, but one shared login would still let the API query RAG tables directly and bypass the JSON contract.
- **Decision or observation** — Each service has its own login role that owns exactly one schema: `app_svc` owns `app` and `rag_svc` owns `rag`. `db/init` creates the roles, the schemas and pgvector once, as superuser. It does the same in an `abb_test` database for integration tests. Each service runs its own Alembic migrations, with the version table in its own schema. Migrations run when the container starts.
- **Practice to keep or change** — Pass data between services only over HTTP/JSON. A check on 2026-12-20 confirmed that `app_svc` gets `permission denied for schema rag`, and vice versa.
- **Follow-up** — Recreate the roles in the Cloud SQL setup (Day 6). Running migrations at container start is safe with one instance. Before Cloud Run scales past one instance, move them to a job.

## 2026-12-20 — Validate contracts at every boundary and generate the frontend types

- **Context and evidence** — The assignment requires JSON between microservices. A Python model and a hand-written TypeScript type can drift apart without any error.
- **Decision or observation** — `packages/contracts` holds Pydantic models with `extra="forbid"`. The API's RAG client parses every response into these models. Frontend types are generated from the API's OpenAPI schema with `openapi-typescript`, pinned to 7.13.0 and run through `npx`. It needs the TypeScript 5 compiler API, while the app uses TypeScript 7. CI regenerates the schema and the types, and fails on any difference.
- **Practice to keep or change** — A malformed RAG response is rejected as a contract violation and returned to the browser as a 502, never passed through. Unit test: `services/api/tests/test_snapshots_proxy.py`.
- **Follow-up** — Streaming events (Day 3) need the same treatment: define the event types in contracts, not ad hoc.

## 2026-12-20 — abb-bank.az rejects a plain HTTP client

- **Context and evidence** — This was the first request of the Day 1 site inspection.
- **Decision or observation** — `GET https://abb-bank.az/` from curl with a custom crawler User-Agent returned HTTP 403 with the body "Forbidden, please contact the administrator." `robots.txt` returned 200. It allows all agents except `ia_archiver`, disallows `/cgi-bin/` and `/*.php`, and lists `/sitemap.xml`. Unconfirmed hypothesis: a web application firewall filters requests by User-Agent or client fingerprint.
- **Practice to keep or change** — How the scraper identifies itself is a decision to record, not something to tune quietly. The crawl report records each 403 as `failed` with its HTTP status, so stated coverage stays honest.
- **Follow-up** — Settle the scraper's request identity. Then inspect the sitemap and two card pages, and trace one tariff value (Day 1 acceptance check).

## 2026-12-20 — Extract page content from the CMS payload, not the rendered HTML

- **Context and evidence** — I inspected the site in a real Chrome session, which abb-bank.az serves normally; the 403 [above](#2026-12-20--abb-bankaz-rejects-a-plain-http-client) applies only to the plain client. Reference page: `/ferdi/kartlar/kredit-kartlari/tamkart-visa-classic`.
- **Decision or observation** — The site is built with the Next.js App Router on a headless CMS (Strapi-style `__component` types, with assets on `cdn.abb-bank.az`).
  - **Rendering:** the tariff tab ("Tariflər") and the FAQ answers ("Sual-cavab") do not appear in any rendered HTML element. They exist only in the React Server Components payload (`self.__next_f.push` scripts) as CMS JSON. Parsing only the visible markup would drop every fee.
  - **Page boundary:** the page's own content is the entry whose `slug` matches, in its `sections` array. Other components in the payload, such as calculators and the currency widget, belong to the layout and menu.
  - **Formats:** tariffs are `tabs.terms-grid` objects with `{label, term}` rows. Values are verbatim text, often with line breaks and markdown links. FAQs are `faq.repeatable-faq-group` objects with `{trigger, content}`, where the content is HTML. No `table` field was populated on the pages checked. Carousels repeat the same text up to four times.
- **Practice to keep or change** — The scraper decodes the RSC payload, finds the page entry and maps its components to export blocks. It records each block's component and CMS ID, so a cited fee traces back to its row. Visible text is the fallback when no page entry is found, and the crawl report records which path each page took. A terms block was added to the export schema for label/value tariffs.
- **Follow-up** — Report how many pages use each path. If Next.js changes the payload format, the fallback count will rise, and the report should make that visible.

## 2026-12-20 — Language versions differ in content, not just wording

- **Context and evidence** — I compared the tariff rows of the same card in Azerbaijani and English.
- **Decision or observation** — The Azerbaijani "Komissiya" row reads: credit side 2.5% (minimum 2 AZN); debit side free up to 3,000 AZN a month, then 1% (minimum 1 AZN). The English row reads only "From 2.5% (minimum 2 AZN)". The English page's `<title>` is just "ABB". Each language holds about 2.4–2.5k sitemap URLs.
- **Practice to keep or change** — Index each language as its own source and keep the `language` on every passage. Do not assume an English page is a full translation. Retrieval for an English question should still be able to reach Azerbaijani evidence for fees. The holdout case `en-tamkart-classic-commission-language-gap` covers this.
- **Follow-up** — Decide on Day 4, from evaluation results, whether retrieval searches all languages or prefers the question's language.

## 2026-12-20 — Crawl scope from the sitemap

- **Context and evidence** — `/sitemap.xml` lists 7,424 URLs with `lastmod` (2025-03-14 to 2026-12-18): about 2,549 in Azerbaijani, 2,446 in Russian and 2,429 in English. Of the 2,549 Azerbaijani URLs, 1,226 are procurement tender notices (`haqqimizda/satinalmalar/musabiqelerin-elani`), 625 are news and 254 are campaigns. Retail (`ferdi`) and business (`biznes`) product pages number about 90 each, with 29 retail card pages. About 150 standalone question-style help pages also sit at the site root.
- **Decision or observation** — Seed the crawl from the sitemap, not from link discovery. Card product pages link one shared tariff PDF (`Oed_nis_kartlari_06_10_2026_….pdf`, dated 6 Oct 2026).
- **Practice to keep or change** — Crawl the whole sitemap, as the brief asks for all textual content. Record procurement notices as `skipped: out of scope` in the report, not silently. Decide what gets indexed and stored in the browser after measuring the real export size against localStorage (Day 2).
- **Follow-up** — Measure the export size with and without news and procurement notices. Check whether the tariff PDF has extractable text.

## 2026-12-20 — The scraper requests pages with browser-like headers

- **Context and evidence** — This revises the [403 entry](#2026-12-20--abb-bankaz-rejects-a-plain-http-client). The options were browser-like headers, an honest crawler name with a request to ABB to allow it, or a headless browser. The user chose browser-like headers. ABB's brief asks for this site to be scraped, and `robots.txt` permits crawling. With a Chrome User-Agent, `Accept` and `Accept-Language`, HTTPX received 200 for the homepage, the sitemap and a card page (0.1–0.3 s each).
- **Decision or observation** — `abb_scraper.crawl.BROWSER_HEADERS` is the single place these headers are set.
  - **Load:** 3 workers, each waiting 0.5 s after a request. Retries use backoff on 429 and 5xx only.
  - **Rules:** `robots.txt` is honoured, including its `*` and `$` wildcards, which the standard library parser ignores.
  - **Scope:** URLs come from the sitemap; procurement notices are skipped without being fetched.
  - **Report:** every discovered URL has one outcome in `<export>.report.json`.
- **Practice to keep or change** — Keep the load low, and say in the README that the scraper presents itself as a browser. A 403 is recorded as `failed: HTTP 403`, never retried in a loop.
- **Follow-up** — If ABB starts blocking these requests too, the crawl report will show `HTTP 403` failures. Stop there and revisit the options rather than escalating.

## 2026-12-20 — Page entries with empty content are authoritative; dedupe by content

- **Context and evidence** — A 40-page trial crawl sent `haqqimizda/sustainability` to the HTML fallback, and flagged four category pages as its duplicates. Their CMS entries exist, but their `sections` lists are empty, so the fallback scraped identical menu and footer text.
- **Decision or observation** — If the CMS entry matching the slug holds nothing beyond its title, the page is skipped as `no content in CMS entry`. The HTML fallback runs only when no entry matches. Duplicates are found by language and content hash. The copy served at its own canonical URL is kept, and the others are reported with `detail` pointing to it. The crawl report moved out of the export into its own file, because 7,424 per-URL entries came to about 1.1 MB, far more than the trial's 36 pages.
- **Practice to keep or change** — A fallback that returns the same text for many pages is extracting page chrome. The duplicate check exposes this, so read the duplicate count in every crawl summary.
- **Follow-up** — The full crawl (below) gives the real counts for each path.

## 2026-12-20 — First full crawl: complete coverage, but the export is twice the localStorage budget

- **Context and evidence** — Full sitemap crawl, `data/exports/abb-2026-12-20.json`, which took about 19 minutes at about 3.4 pages per second.
- **Decision or observation** —
  - **Outcomes:** of 7,424 URLs, 3,550 pages were extracted (az 1,251, en 1,127, ru 1,172) and 0 failed. 3,679 procurement notices were skipped as out of scope, 145 as duplicates and 50 as empty CMS entries.
  - **Paths:** 3,539 pages came through the CMS path and 11 through the HTML fallback.
  - **Blocks:** 24,184 paragraphs, 8,100 headings, 2,225 lists, 2,076 FAQ pairs, 605 terms blocks and 114 tables. 20 distinct linked documents.
  - **Size:** 12.4 MiB of JSON (~10.6 M characters), 2.6 MiB gzipped. News is 45% of it, campaigns 16% and standalone help pages 14%. Product sections are about 25%.
  - **Day 1 check:** TamKart Classic → Tariflər → Komissiya is in the export as term #11861 of `tabs.terms-grid` #1609, with both conditions verbatim.
- **Practice to keep or change** —
  - **Fallback bug:** all 11 fallback pages were English or Russian entries whose `slug` has editor typos while their `url` field matches the path. Entry matching now prefers `url`, which brings all 11 onto the CMS path.
  - **Junk bug:** the fallback also leaked React's `$!/$` markers, and one CMS page leaked a Word `[endif]`. Both came from HTML comments, which are now skipped. Re-crawling the 12 affected URLs gave 12 CMS pages with no junk.
  - **Translation gaps:** some `/ru/` pages carry Azerbaijani text, so the URL language is not always the text's language.
- **Follow-up** — Day 2:
  - Regenerate the export with these fixes, freeze it and record its checksum.
  - Decide what the browser stores. Plain JSON does not fit in about 5 M characters. The options are lossless compression (gzip is about 4.7× smaller) or storing a subset, such as products and help pages without the news archive.

## Entry template

### YYYY-MM-DD — Short decision or lesson

- **Context and evidence** — What prompted the entry? Link the case, commit, or experiment if available.
- **Decision or observation** — What did we choose, or what actually happened? Include the conditions that mattered.
- **Practice to keep or change** — What should we repeat, avoid, or try next, and why?
- **Follow-up** — How will we verify the effect? Link the result or superseded decision when available.
