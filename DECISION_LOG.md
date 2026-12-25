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

## 2026-12-20 — Fetch runtime data from the site's own sources; export branches and ATMs as service points

- **Context and evidence** — The user pointed out that "which branch or ATM is closest to me" is a likely top question, but the export had no branch or ATM data. The site's JavaScript showed why: the browser fills the service-network map and other widgets after the page arrives. The data comes from Next.js server actions (`getBranches`, `getCurrency`, `getDepositCalculator`, …) and a JSON gateway (`/web-api/service-network/atm`, `/web-api/cashback-categories`, …). Each page's CMS entry holds only a placeholder component.
- **Decision or observation** —
  - **Sources:** the scraper calls the same sources the pages call, in az, en and ru. Server-action ids change with each deployment, so they are read from the home page's scripts.
  - **Language:** server actions take it from the path they are posted to; the gateway takes it from `Accept-Language`.
  - **Placement:** each source is rendered where its placeholder sits:
    - FaydaMax tiers and FAQ;
    - cashback categories;
    - 223 Faydalı Club partners with their malls;
    - 78 awards;
    - currency tables, using the six tabs the page shows rather than the 16 internal rate types;
    - deposit, cash-loan, car-loan and mortgage calculator rates;
    - the AI Nur page.
  - **Labels:** table labels follow the visible UI. The currency tab labels were read in all three languages; the Azerbaijani calculator labels were read from the pages, and the English and Russian ones are translations.
  - **Service points:** branches, departments, ATMs, payment terminals and offices abroad are exported with coordinates, hours, phones, metro stations and the site's filter labels ("Həftəsonu işləyən filiallar", "Seyf olan filiallar", "Cash-in", "24/7"). That makes "nearest" a distance query rather than a text search.
  - **Left out on purpose:** branch directors' names (no answer needs them) and phone fields holding placeholders or coordinates.
- **Practice to keep or change** —
  - **Census:** every component that yields no text is counted, with example pages in the report. The census found gaps that had been in the export since the first crawl:
    - tables stored as HTML strings;
    - untitled fee records (DigiTransfer by country);
    - documents inside report tabs.
  - **Use it:** read the census after every crawl. It now lists only two explained items.
- **Follow-up** — Day 4: answer location questions from service points. Use browser geolocation, or an area name matched against the bank's own addresses and metro stations; no third-party geocoder by default.

## 2026-12-20 — Extract linked PDFs as pages; keep the regulatory archive out of the default scope

- **Context and evidence** — The first export listed 20 linked documents and extracted none. Two gaps:
  - **Missing link source:** documents attached through CMS file fields were never recorded.
  - **Size of the archive:** the reports page alone attaches 499 PDFs (about 373 MB) of quarterly regulatory disclosures since 2016.
- **Decision or observation** —
  - **Pages:** linked PDFs become pages with `extraction: document`, so a PDF linked from 30 pages is stored once.
  - **Library:** pdfplumber keeps tables as rows and columns ("1.1.1 · 1 illik · VISA Classic → 10"); pypdf flattened them into one stream.
  - **Titles:** taken from descriptive link text, else the file name. Link texts like "View all tariffs" and PDF metadata titles ("PowerPoint Presentation") are not used.
  - **Language:** detected from the text, because Russian pages link Azerbaijani PDFs.
  - **Scope:** the 547 investor and regulatory documents are recorded with their tab names. Which of them to extract was left to the user (see the archive entry below).
  - **Not extracted:** non-PDF files, including the prize-draw winner spreadsheets, which hold personal data.
- **Practice to keep or change** —
  - **Scanned PDFs:** 16 have no text layer (among them the corporate presentation and a cash-loan leaflet). They are reported, not OCR'd.
  - **Broken links on the site:** 8 linked files no longer exist, including the Russian card-tariff PDF and the Bizkart tariffs.
  - **Footnote markers:** superscripts glue onto table values ("5005" is 500 with footnote 5).
- **Follow-up** —
  - The user decided to leave scanned PDFs out (no OCR). The archive scope was left to the user (see the archive entry below).
  - Superseded versions of the standard terms (2021–2023) are extracted next to the current one (17.09.2026). Retrieval should prefer the latest version.

## 2026-12-20 — Second full crawl: runtime data, documents, and service points included

- **Context and evidence** — `data/exports/abb-2026-12-20.json`, crawled with the fixes above. The report also covers runtime requests and documents.
- **Decision or observation** —
  - **Pages:** 3,558 (az 1,255, en 1,129, ru 1,174), all through the CMS path; the HTML fallback was not needed.
  - **Documents:** 159 (az 118, en 33, ru 8).
  - **Service points:** 3,894 (per language: 79–80 branches, 8–9 departments, about 937 ATMs, 271 payment terminals, 2 offices abroad), all with coordinates.
  - **Runtime requests:** 182, none failed.
  - **Blocks:** table blocks rose from 114 to 203 and terms blocks from 605 to 864.
  - **Size:** 18.6 MiB of JSON (16.7 M characters): pages 11.4 M, documents 3.9 M, service points 1.3 M. Gzipped: 4.0 MiB.
  - **Census:** two explained items. The mortgage page's construction partners are logos with no names. Six English or Russian help pages have FAQ headings with no questions in the CMS.
- **Practice to keep or change** — Uncompressed JSON is more than three times the roughly 5 M characters localStorage holds. Gzip bytes packed two per UTF-16 code unit would take about 2.1 M characters. Base64 would take about 5.3 M and would not fit.
- **Follow-up** — Day 2:
  - Measure the real quota in Chrome and store the dataset compressed.
  - After the archive decision, regenerate the export, freeze it and record its SHA-256. The current export predates the content-hash fix, so it still holds a few duplicate PDFs.

## 2026-12-20 — Report pages: extract the latest edition of each periodic report

- **Context and evidence** — The user chose to include the latest edition of each archive report type. Periodic series are not only on the reports page:
  - **Documents page** (`/haqqimizda/senedler`): earnings per share since 2018, shareholder structure since 2019, related-party transactions, auditor information and complaint summaries.
  - **Standard-terms page:** lists five superseded versions of the terms next to the current one.
  - **Investor relations and procurement reports:** repeat subsets a quarter or a year behind.

  About 650 PDFs are linked only from these pages.
- **Decision or observation** —
  - **Default scope** (`--archive latest`): every undated document (tariffs, forms, policies) and the latest edition of each periodic report type. `all` and `none` remain available.
  - **Report type:** the link title without its period, compared as a set of words. Periods are parsed from Azerbaijani, English and Russian titles: quarters, month counts and dates.
  - **Picking the edition:** within one page, the CMS order decides (newest first), because titles carry typos: "First quarter of 20256" is the third-quarter 2026 file. Between pages, the later period wins.
  - **Stale types:** an edition more than a year behind the newest document in its tab is a renamed or discontinued type, and is left out.
  - **Per language:** the choice is made per language. An English or Russian page that lags a year adds one older, small file at most.
- **Practice to keep or change** —
  - **The leak:** a document also linked from an ordinary page is always in scope. That is how the superseded terms slipped through until the standard-terms page was listed as a report page.
  - **Check after each crawl:** scan ordinary pages for dated series. Only the standard-terms page had one; the policies page holds two different current documents.
- **Follow-up** — Third full crawl:
  - **Documents:** 138 extracted (az 97, en 33, ru 8), with 1,206 tables.
  - **Report pages:** 73 documents extracted; 555 older or discontinued editions recorded and skipped.
  - **Standard terms:** only the current version (17.09.2026) is extracted.
  - **Size:** 17.1 M characters (19.1 MiB), 4.2 MiB gzipped. Documents account for 4.4 M characters.
  - **Checksum:** SHA-256 `7bd85c339f86cb7a109b8496232bd373b42f212e9a6e2d1a2f6887d3c1f98ff1`.

## 2026-12-20 — Browser storage: gzip, packed 15 bits per character, fits the export in localStorage

- **Context and evidence** — The frozen export is 19.1 MiB (17.1 M characters). Measured in Chrome by binary search: the origin's localStorage quota is 5,234,375 characters. It is the same for ASCII and non-ASCII text, so the quota counts UTF-16 code units, not bytes.
- **Decision or observation** —
  - **Format** (`frontend/src/storage.ts`): gzip through `CompressionStream`, then 15 bits per UTF-16 code unit, offset by 0x1000 so no unit is a surrogate. Plain JSON is 3.3 times the quota. Base64 of the gzip would need 5.6 M characters, which does not fit.
  - **Result:** 2.35 M characters stored (gzip 4.2 MiB), 45% of the quota. On reload the page rebuilds the file and checks its SHA-256 before using it.
  - **Upload:** the same gzip bytes are sent with `Content-Encoding: gzip`, 4.2 MiB instead of 19.1 MiB. The RAG service caps the compressed size at 64 MiB and the decoded size at 256 MiB.
  - **Quota failure:** a `QuotaExceededError` stops the upload, and the page says how many characters the dataset needs. The previous copy is removed before saving, so the two never share the quota.
- **Practice to keep or change** — Measured in Chrome only. Firefox and Safari quotas were not measured. The export can grow about 2.2 times before it no longer fits.
- **Follow-up** — Checked in the browser: upload, reload, recovery with a verified checksum, and indexing from the stored copy.

## 2026-12-20 — Structure-aware passages, one per service point

- **Context and evidence** — `services/rag/src/abb_rag/chunking.py`, applied to the frozen export.
- **Decision or observation** —
  - **Prose:** split at heading and paragraph boundaries. A passage holds up to 1,500 characters (about 500 tokens of Azerbaijani). A section under 450 characters absorbs its subsections. When a long section is split, the next passage repeats up to 150 characters of overlap.
  - **FAQ:** a question stays with its answer.
  - **Tables and terms:** split by row groups. Each group repeats the caption, header rows and footnotes, so "1 AZN" keeps its "domestic ATMs" qualifier.
  - **Service points:** one passage per branch or ATM, with localized labels. Distance questions will use the structured rows (Day 4).
  - **Embedding input:** page title, heading path, then the text. The saved passage text is kept separately for **View source**.
  - **Result** (chunker version 4): 19,502 passages. That is 10,693 prose (average 860 characters), 3,894 service points (121), 2,616 table (548) and 2,299 FAQ (317). By language: az 8,379, en 6,108, ru 5,015.
- **Practice to keep or change** —
  - **Version 2:** a terms row longer than a passage was not split. One legal clause gave 3,404 characters.
  - **Version 3:** some PDF tables have a 900-character caption and a 1,000-character "header" that is really a clause. Repeating them made 2,400-character passages. A context line over 300 characters is now kept whole once and repeated only in short form.
  - **Overlap:** it comes on top of the limit, so prose reaches 1,647 characters.
  - **Version 4** (from the review on 2026-12-21): a passage with no letters at all is dropped. Those were 307 PDF chart labels and page numbers (`31% / 69%`, `37`); they answer nothing, but their embedding input carries the page title, so they competed for search slots. Numbers next to words are kept.
- **Follow-up** — Chunk size and overlap stay open until the Day 5 comparison on labeled cases.

## 2026-12-20 — Embeddings: reuse by input hash, store as they arrive, pace to the token limit

- **Context and evidence** — The first full indexing run failed after 6,605 of 19,781 passages with `RateLimitError`. The account's limit for `text-embedding-3-small` is 1,000,000 tokens per minute (5,000 requests). Four concurrent batches of 256 inputs went past it within 40 seconds. The SDK's retries gave up, and every vector from that run was lost with it.
- **Decision or observation** —
  - **Pacing** (`embeddings.py`):
    - requests share a budget of 900,000 tokens per minute (`RAG_EMBEDDING_TOKENS_PER_MINUTE`), estimated at 3 characters per token and corrected by the usage the API reports;
    - a 429 waits for `x-ratelimit-reset-tokens`;
    - an exhausted quota (`insufficient_quota`) is reported as a billing problem.
  - **Storing:** all passages are written first. Vectors are then written as each group of 1,024 inputs comes back, so a failed run keeps what it paid for.
  - **Reuse:** `embedding_key` = SHA-256 of model, dimensions and input. Before embedding, a snapshot copies vectors from any earlier passage with the same key, failed runs included.
  - **Results:**
    - full index: 18,440 distinct inputs in 5 min 13 s, with no rate-limit wait;
    - re-index after a chunker change: 72 and 94 new inputs, in 23 and 41 seconds;
    - cost: about $0.09 per full index, estimated from 12.9 M characters of input; about $0.13 in all including the failed run.
- **Practice to keep or change** —
  - **Slow reuse query:** copying vectors with one `UPDATE … FROM (SELECT DISTINCT ON …)` ran for more than 2 minutes 40 seconds against the freshly inserted, unanalyzed rows, and was cancelled. Reuse now reads by key in batches of 1,000 and updates by key, using the key index.
  - **Migration names:** Alembic's naming convention doubled the constraint names in 0001 (`ck_datasets_ck_datasets_status`). Migration 0002 renames them; explicit names are wrapped in `op.f()`.
- **Follow-up** — A test covers a run that fails halfway: the retry embeds only what is missing.

## 2026-12-20 — Freeze the export; dense cosine search is the baseline

- **Context and evidence** — `data/exports/abb-2026-12-20.json`, SHA-256 `7bd85c33…` (full value in the report-pages entry). Indexed through the browser as snapshot `87e0ee80-b425-4e07-a5a9-8a653882d9a7` (chunker version 4). `scripts/check_retrieval.py` asks each labeled question through `/api/search`.
- **Decision or observation** —
  - **Search:** exact cosine distance in pgvector, filtered by snapshot, with no index. The planned hybrid branch (`lexical` tsvector) is filled in but not queried yet.
  - **Quotes:** all five evidence quotes in the seed cases are present in the frozen export.
  - **Results:** 3 of 4 cases have their evidence at rank 1 (scores 0.62–0.75). The miss is `en-tamkart-classic-commission-language-gap`: an English question whose answer is only on the Azerbaijani page. All top 10 hits are English passages.
- **Practice to keep or change** — Dense search alone does not cross languages here. A query is closer to same-language passages about the same card than to the other language's tariff row.
- **Follow-up** — Day 4: hybrid retrieval, plus a cross-language step such as searching the page's other language versions. Measure it on this case and the new ones.

## 2026-12-21 — Review of Days 1 and 2

- **Context and evidence** — The user asked to proof-check everything built so far. The checks:
  - **Clean clone:** the CI steps were run in a fresh clone.
  - **Running stack:** readiness and migration heads.
  - **Passage text:** markup, broken characters and boilerplate, checked by SQL.
  - **Packing:** a Node round-trip test of the 15-bit packing, over every length from 0 to 3,000 bytes and a 5 MB buffer.
  - **Citations:** the citation URLs, checked against the live site.
  - **Search:** a query plan and the latency of search.
  - **Code:** a read of ingestion, the upload and search routes, browser storage and the API proxy.
  - **Assignment:** a check against the assignment's requirements.
- **Decision or observation** —
  - **Clean:**
    - the clone passes every CI step;
    - the history holds no API key, and `.env` and `data/` are untracked;
    - passages hold no HTML, entities, replacement characters or script markers;
    - repeated boilerplate is 1.8% of passages;
    - packing round-trips at every length and detects truncation.
  - **Service-network citations:** branch and ATM passages cite `/filiallar`, `/atm`, `/terminallar`, `/shobeler` and `/xaricde`. These pages load their lists at runtime, so the crawl has no entry for them, and their passages were titled with the raw URL. The URLs are real: they return 200 where an unknown path returns 404. They now carry localized titles (`Bankomatlar`, `Branches`, `Филиалы`). The English and Russian URLs redirect to the Azerbaijani page; that is the site's behavior.
  - **Fixed:**
    - letterless passages (see the chunking entry);
    - "Index again" was offered for a copy whose checksum failed, and hidden after a failed send when an earlier snapshot ID was stored;
    - the API turned the RAG service's stated 503 reasons ("OPENAI_API_KEY is not set") into a bare "unavailable"; it now forwards them.
  - **Measured, not changed:** search takes 330–460 ms per warm request, including the OpenAI call that embeds the query. The exact scan reads all of a snapshot's vectors (about 120 MB of buffers) and takes about 0.36 s under `EXPLAIN ANALYZE` with five snapshots stored.
- **Practice to keep or change** — The chat must appear only after a snapshot is ready: the assignment says "upon successful data processing".
- **Follow-up** — Day 5: decide the vector index type from these latency numbers and the evaluation. Day 3: keep the chat hidden until a snapshot is ready.

## 2026-12-21 — Answer model: gpt-6-luna by default, compared on Day 5

- **Context and evidence** —
  - **Prices** per 1M tokens, input / output, standard tier, from OpenAI's pricing page:
    - gpt-6.2-sol: $2 / $10
    - gpt-6.1-terra: $1 / $5
    - gpt-5.4-mini: $0.75 / $4.50
    - gpt-4.1-mini: $0.40 / $1.60
    - gpt-5.4-nano: $0.20 / $1.25
    - gpt-6-luna: $0.10 / $0.50
  - **Speed:** time to first text, one probe each:
    - gpt-4.1-mini: 0.6 s
    - gpt-5.4-mini: 0.8 s
    - gpt-6-luna: 1.0 s
    - gpt-6.2-sol: 2.4 s
    - gpt-6.1-terra: 3.5 s, after 83 reasoning tokens
- **Decision or observation** —
  - **Default:** `gpt-6-luna`, set with `RAG_ANSWER_MODEL`.
  - **Use in the Day 3 acceptance:** 1,200–1,850 input tokens and 23–164 output tokens per answer, about $0.0002 each. The first words came 0.8–2.5 s after the search finished.
  - **Answer length:** capped at 1,000 output tokens, including any reasoning tokens.
  - **Prompt:** the prompt carries a version (1), stored on each message. It asks for:
    - every condition the source states, for example both the credit side and the debit side of a fee;
    - the answer in the question's language;
    - plain text, with a citation [n] for each fact;
    - "the uploaded data does not contain this" when no source supports an answer.
- **Practice to keep or change** — Choose the model by measurement, not by its tier: the cheapest model answered the labeled fee question completely.
- **Follow-up** — Day 5: run gpt-6-luna, gpt-5.4-mini, gpt-6.1-terra and gpt-6.2-sol on the ~30 labeled cases. Keep the cheapest that is not clearly worse.

## 2026-12-21 — Answers stream as server-sent events, citations are checked by the server, and every outcome is recorded

- **Context and evidence** — The assignment asks for questions, answers and timestamps in a database. The roadmap asks for interrupted answers to be recorded apart from completed ones.
- **Decision or observation** —
  - **Stream:** the browser reads server-sent events with `fetch`, relayed from the RAG service by the API. The events come in this order:
    1. `message`, from the API;
    2. `status: searching`;
    3. `sources`;
    4. `status: writing`;
    5. a `delta` for each piece of text;
    6. `done` or `error`.
  - **Citations:**
    - the eight sources are numbered [1]–[8];
    - the server maps cited numbers to passage IDs and drops numbers it did not send;
    - an answer counts as found when it has at least one valid citation;
    - an answer without one counts as not found in the data.
  - **Recording:** the API stores the message as `streaming` before calling the RAG service, then updates it once:
    - **completed** after `done`;
    - **failed** after an `error` event, a stream that ends early, or a refusal from the RAG service;
    - **interrupted** after Stop or a closed tab.
    The update runs in a shielded block, so a cancelled request is still recorded. At start the API marks messages left `streaming` for over 10 minutes as failed.
  - **Stop:** the browser aborts the request, the API closes the RAG stream, and the RAG service closes the OpenAI stream.
  - **Sources panel:** a citation opens the saved passage (`GET /api/passages/{id}`) with its title, section and collection date. The live page is only a link, because it may have changed since.
- **Practice to keep or change** — Record the outcome on the server, because a browser that closes cannot report it.
- **Follow-up** — Day 4 follow-up questions use the same conversation. The message row already has `resolved_query` for the rewritten question.

## 2026-12-21 — Trace ID and JSON logs, without conversation text

- **Context and evidence** — The architecture asks for structured logs with a trace ID, and keeps user conversations out of operational logs.
- **Decision or observation** —
  - **Trace ID:** the API creates one for each question, sends it to the RAG service as `X-Trace-Id`, and stores it on the message.
  - **Log lines:** both services log JSON lines with the trace ID:
    - the RAG service: "answer completed", or "answer stopped before it finished";
    - the API: "answer recorded".
  - **Contents:** timings, token counts, model, outcome and IDs, but never the question or answer text. A search of the acceptance logs for words from the questions found nothing.
- **Practice to keep or change** — Join the logs and the database by trace ID. Read questions only from the database.
- **Follow-up** — Day 5: OpenTelemetry spans and Prometheus metrics.

## 2026-12-21 — Interaction chart: outcomes per hour or day, with empty periods shown

- **Context and evidence** — The first chart showed only the hours that had questions, which compresses time. It also refreshed before the server had recorded a stopped answer, so that answer was missing.
- **Decision or observation** —
  - **API:** `GET /api/analytics/interactions?bucket=hour|day&tz=…&days=…` returns every hour or day of the window, with zeros where nothing was asked. Periods are cut in the viewer's time zone, half-hour offsets included.
  - **Page:**
    - two views: the last 24 hours per hour, or the last 7 days per day;
    - stacked bars by outcome: answered with a source, not found in the data, stopped by the user, failed;
    - four tiles: questions, the answered share, the not-found share, and the median time to first words;
    - a table view.
  - **Timing:** time to first words is measured by the API from when the question is stored, so it includes the search.
  - **Colors:** four categorical colors. A validator checked that they stay distinct for color-blind readers on the light and dark backgrounds. Three of them have less than 3:1 contrast on white, so the legend, tooltip and table carry each outcome's name.
  - **Refresh:** while an answer is in progress, the chart reads the numbers again every 1.5 s, up to 20 times.
  - **Loading:** Recharts loads apart from the chat: 75 kB gzipped for the page, 119 kB for the chart.
- **Practice to keep or change** — Fill empty periods on the server, so every client gets an even time axis.
- **Follow-up** — Day 5: add stage latencies when Prometheus metrics are in.

## 2026-12-21 — Review of Day 3: failure cases, and the brief checked line by line

- **Context and evidence** — Before Day 4, every requirement in the brief was checked against what is built. The checks ran against the live stack, in Chrome and with scripts:
  - **API:** 6 bad uploads; 7 invalid questions, conversations and IDs; bad chart parameters, including SQL and path-traversal strings in the time zone.
  - **Off-topic questions:** general knowledge, a coding task, two prompt injections, a competitor's rates, and markup in a question.
  - **Outages:** the RAG service stopped, no OpenAI key, an unknown answer model, the database stopped, the API restarted mid-answer, and a client that disconnects.
  - **Browser, on a fresh origin:** chat hidden without a dataset; non-JSON and wrong-shape files; the full 19 MiB upload; a stored copy changed by one character; a question of spaces; injected script in a question; the RAG service down; "Remove from browser".
- **Decision or observation** —
  - **Held up:**
    - every bad upload and invalid parameter is refused with a reason;
    - off-topic and injected questions get "the uploaded ABB data does not contain…" with no citation;
    - typed markup shows as text and never runs;
    - a disconnect is recorded as interrupted, and an unknown model as failed;
    - the services recover by themselves when the database returns.
  - **Fixed:**
    - a question of only spaces reached the model; questions are now trimmed before the length check;
    - with no OpenAI key, questions and search said "Indexing is unavailable"; they now say "Search and answers are unavailable";
    - with the database down, questions and the chart returned a bare 500; both services now return 503 "The database is unavailable.";
    - an answer cut off by an API restart stayed `streaming` indefinitely; a sweep at start and then every minute now marks answers older than 5 minutes as failed (a late finish still records its real outcome);
    - questions still being answered were in the tile total but not in the bars; the tooltip and table now show them;
    - a stored copy too damaged to decompress showed "TypeError: Failed to fetch"; it now shows the checksum mismatch;
    - failure notes in the chat were grey instead of red.
  - **Retrieval misses (Day 4):** "ABB-nin SWIFT kodu nədir?" and "ABB-nin baş ofisi harada yerləşir?" get "not found", though the Rekvizitlər page states both. Dense search ranks that page in its top 8 only when the question says "rekvizitləri" or "ünvanı". Exact duplicates take 10.5% of passages and crowd the candidates.
  - **Where the build reads the brief deliberately:**
    - **"All textual content":** procurement notices (3,679) and older report editions (555) are skipped, and recorded in the crawl report.
    - **"A Docker image":** the brief also asks for microservices. Each service has its own image, and one Compose command starts them with Postgres.
    - **"Using JSON format":** requests and every event are JSON; the answer itself streams as server-sent events.
- **Practice to keep or change** — Review a milestone with its failure cases, not only the path that works. Most of these bugs appear only when a service is down or a request is cut off.
- **Follow-up** — Day 4: hybrid search and duplicate removal, with the two misses added as evaluation cases. Day 6: protect uploads and cap question volume on the public deployment.

## 2026-12-21 — Guardrails: moderation before the answer model, a fixed sentence for unsourced replies, card numbers removed

- **Context and evidence** — The Day 3 review found that off-topic and injected questions were already answered with "not found", but only because the prompt asks for it. Nothing stopped a reply without a citation from being shown, nothing screened abusive questions, and card numbers typed into a question would have been stored and sent to OpenAI.
- **Decision or observation** —
  - **No source, no answer (RAG service):**
    - a reply with no valid citation is replaced by a fixed sentence, written in code, in Azerbaijani, English or Russian;
    - the language comes from the reply's script, not the question's. People often type Azerbaijani without ə, ş or ı; the model writes them. A quarter or more Cyrillic letters means Russian, so Russian with Latin product names stays Russian;
    - the streamed text is still shown while it arrives, then swapped. The `done` event carries `guardrail` and `replacement`, and the API stores the shown text in `answer` and the model's text in `model_answer`.
  - **Moderation (RAG service):**
    - `omni-moderation-latest`: free, and separate from the answer model;
    - it runs alongside the embedding and search, and the answer waits for both;
    - a flagged question gets a fixed refusal in the question's language. It ends with `done` and no sources, and the answer model is never called;
    - if the check fails, the question is answered and a warning is logged: blocking every question during an outage would hurt more.
  - **Card numbers and IBANs (API):**
    - 13–19 digits that pass the Luhn check, and IBANs that pass mod-97, are replaced by "[card number removed]" or "[IBAN removed]";
    - the API does this before the question is stored or sent anywhere. The `message` event carries the stored question and what was removed, and the page shows a warning;
    - check digits keep phone numbers, amounts, dates and codes, which fit the same shapes but rarely pass. A match that runs on into the next number is cut back to the longest group that passes;
    - IBANs go first, because their digit runs could otherwise pass as card numbers. The bank's own IBAN is removed too if a user types it; that is accepted.
  - **Outcome:** a declined question is completed, with `guardrail = moderation`. Analytics counts "declined" apart from "not found", and the migration is 0003.
- **Results** —
  - **Live:** a threat was declined (moderation 1.6 s on the first call after a restart, 0.6–1.1 s after). An off-topic English question was replaced in English, a Russian one in Russian.
  - **A test card number that fails Luhn was kept,** as designed; a valid one was removed and never reached the RAG service's logs.
  - **Cost of moderation:** when it is slower than the search, the answer waits for the difference. One question waited about 0.5 s (moderation 1.09 s, search 0.60 s).
- **Practice to keep or change** — Write refusals and replacements in code, never ask the model for them, so they cannot be talked out of. Keep the model's original text for review.
- **Follow-up** —
  - **Day 4:** clarifying questions are their own reply type and skip the citation check. The question rewrite must wait for the moderation result.
  - **Day 5:** measure the moderation wait across the evaluation set. If it often exceeds the search, start the answer model alongside it and hold the text until the check passes.

## 2026-12-21 — Recent questions: an operator's table with outcome filters and cursor paging

- **Context and evidence** — The chart counts outcomes but does not show what was asked or answered. Reviewing a "not found" or a declined question meant querying the database.
- **Decision or observation** —
  - **API:** `GET /api/messages` returns questions newest first, with answer, outcome, time to first words, citations and removals.
    - Paging uses a cursor: `before` is the last message's ID, and the next page starts below its (time, ID), so new questions don't shift pages.
    - `outcome` filters can repeat: answered, not found, declined, stopped, failed, in progress. One set of rules defines them in SQL and for a loaded row.
  - **Page:**
    - the table sits under the chart: time, question, outcome (a color mark and a word), time to first words, and the answer's first line;
    - a row opens the full question and answer, with its cited passages in the source panel;
    - it reloads with the chart, keeping the rows already loaded;
    - "Load more" adds 10.
  - **Chart:** "Declined" is the fifth series, in categorical slot 5 (magenta, `#ee7fac` light, `#e24d8b` dark). The validator passed all five slots in both modes. In light mode four colors are below 3:1 contrast on white, and the table view relieves that, as before.
  - **Audience:** the brief names none, so the page is one operator's view (see the architecture record). Day 4b limits the table and the chart to operators.
- **Practice to keep or change** — Name outcomes in one shared module for the chart, its legend and the table, so a color always means the same outcome.
- **Follow-up** — Day 4b: operators only; guests and customers see their own conversations.

## 2026-12-22 — Hybrid search: keyword and dense ranks per language, fused, one copy per text

- **Context and evidence** — Dense search alone found the evidence for 3 of the 6 seed cases. It missed exact terms: "ABB-nin SWIFT kodu nədir?" and "ABB-nin baş ofisi harada yerləşir?" are answered on the Rekvizitlər page, which ranked 19th and 99th. English questions also missed facts that only the Azerbaijani pages state.
- **Decision or observation** —
  - **Keyword search (PostgreSQL `simple` configuration, GIN index, filtered by snapshot):**
    - **weight A** holds what a passage is about: the page title and headings, a table's row labels ("SWIFT kodu", "VÖEN", "Kredit müddəti") and an FAQ entry's question. The passage text is weight B. Migration 0003 rewrites existing snapshots; ingestion writes the same expression;
    - **query terms:**
      - endings are stripped (Azerbaijani case, possession and plural; Russian and English endings), and the rest is matched as a prefix ("ofisi" becomes `ofi:*`);
      - question words and "abb" are dropped: "abb" is in 44% of passages, and every question means it;
      - "İ" is lowered the way PostgreSQL lowers it;
    - **scoring:** each term's match is weighted by its rarity in the snapshot (BM25 inverse document frequency). Adjacent question words also count as a phrase: "baş ofis" is in 46 passages, "baş" in 1,694.
  - **Per language:** dense and keyword search each rank 40 candidates within Azerbaijani, English and Russian. Reciprocal rank fusion (k = 60) weights the question's language 1.0 and the others 0.5; on a tie, the question's language goes first.
  - **One copy per text:** 10% of passages repeat another's text, often Azerbaijani text under an English or Russian address. Copies are reduced to one, the copy in the question's language, at the best score of its copies.
  - **Azerbaijani versions:** after the top 2 English or Russian hits, the passage at the same position on the page's Azerbaijani version is added. Language versions share the URL path and, on product pages, their section order. The Azerbaijani pages are the most complete.
  - **Prompt version 2:** say when a fact comes only from a page in another language, and give both values, each cited, when language versions disagree.
  - **`/api/search`** takes `mode`, hybrid by default; `dense` keeps the baseline for comparison.
- **Results** —
  - **Evaluation set:** 31 cases (22 dev, 9 holdout), including cross-language cases, a known disagreement and 3 follow-ups. Every quote was checked against the snapshot.
  - **Dev cases, evidence among the passages the model sees:** dense 12 of 22; hybrid 22 of 22 (19 single, and 3 follow-ups when joined to their previous question).
  - **Tuning, on dev cases only:**
    - with 20 candidates and before row labels were weighted, an other-language weight of 1.0 found 15, 0.75 found 16, and 0 to 0.5 found 18. At 1.0 each language's best passage ties, and the top 8 fill with the same sections in three languages;
    - row labels at weight A then turned 18 into 21. The bank's details row had ranked 28th of the Azerbaijani passages that mention VÖEN;
    - 30 to 60 candidates per language found 22 at weights 0.25 and 0.5; 20 candidates missed the mortgage term (dense rank 28). The defaults, 40 and 0.5, sit inside that range;
    - holdout cases were not used for tuning.
  - **Answers:** the SWIFT code and the head office are now answered with a citation; both used to say the data lacked them. The TamKart Max grace period is answered as 60 days, with a note that the English summary says 24 months.
  - **Speed:** search 0.3–0.4 s in the database, about 0.9 s through the API with the question's embedding. The answer still waits for moderation when that is slower.
- **Practice to keep or change** — Measure every retrieval change with `scripts/check_retrieval.py` on the dev split, and keep the holdout split for the final check. Label evidence with every passage that answers, not only the first one found: the UPT case first listed only the summary table, while the FAQ answers it too.
- **Follow-up** —
  - **Day 6:** the holdout run. An English question whose answer is only on the Azerbaijani tariff row was asked once through the chat during the acceptance check. It cited the English tariff and missed the debit-side commission, because the Azerbaijani versions follow only the top 2 hits, which were FAQ entries. It was not tuned on.
  - **Day 5:** whether table passages should get their Azerbaijani version first.

## 2026-12-22 — Follow-ups: the answer model decides what it needs, instead of a rewrite step before every search

- **Context and evidence** — The plan was to rewrite every question into a standalone search query before searching. Measured over 30 calls, the rewrite took 1.2–1.6 s with gpt-6-luna, and 1.6–2.8 s with gpt-4.1-mini, on every question. A first question rarely needs it.
- **Decision or observation** —
  - **The first search runs as today,** alongside moderation. A follow-up is searched together with the previous question.
  - **The answer model gets the question, the last 3 turns and the passages,** with tools: search again with its own query, ask which card, find service points, compare cards, list cards. If the passages answer, it answers at once; otherwise it uses at most 2 tools.
  - **The prompt checks "which card?" first,** with a worked example, and location questions always use the location tool.
  - **Reasoning effort `none`:** with tools, Chat Completions allows no other effort for this model ("function tools conflict with the requested reasoning_effort").
  - **The answer model still starts only after moderation passes.**
- **Results** — A prototype over 10 questions, 3 runs each:
  - the right path in 29 of 30. Without the "check first" rule and example, the ambiguous "What is its cashback?" was answered instead of asking, 3 of 3;
  - **time to first words:** answered at once 1.2 s, against 2.4 s today for the same questions (today's answers spend about 1.2 s reasoning); searched again 3.1 s against 3.3 s;
  - about 1,900 input tokens per call, roughly $0.0002–0.0005 per question.
- **Practice to keep or change** — Measure a model step before adding it to every request.
- **Follow-up** — Checkpoint 2 builds the tool loop; Day 5 compares answer quality with reasoning on, through the Responses API, which allows reasoning with tools.

## 2026-12-22 — Conversation: a bounded tool loop, with the decisions that must hold made in code

- **Context and evidence** — Checkpoint 2 builds the design measured the same day (the entry above). The first full run against the real model gave the expected reply in 40 of 48 cases. Each failure was traced before anything was changed.
- **Decision or observation** —
  - **First search of a follow-up:** two searches, merged: the question alone (8 passages), and the question joined to all earlier questions (top 4). Measured on dev questions:

    | Search | Follow-ups | Chains without the name | After a change of topic |
    |---|---|---|---|
    | Question alone | 2 of 3 | 0 of 3 | 76 of 76 |
    | Joined to the previous question (the plan) | 3 of 3 | 0 of 3 | 38 of 76 |
    | Joined to all earlier questions | 3 of 3 | 3 of 3 | 40 of 76 |
    | Alone, plus the top 4 of joined to all | 3 of 3 | 3 of 3 | 76 of 76, by construction |

  - **Tools:** `search`, `ask_which_product`, `list_cards`, `compare_cards`; at most two per question. Strict schemas make the model pick cards from the snapshot's real names, so names need no fuzzy matching.
  - **Settled in code, because the prompt alone did not hold:**
    - never ask "which one?" twice in a row; a clicked option is put back into the question it answers;
    - a question that already names its product is not ambiguous, unless every option is a version of that one card (Platinum credit or debit);
    - options must be products named somewhere, and the sentence itself is fixed text;
    - after `list_cards` the model answers; before, it usually made a needless second search (3.6 s instead of 1.9 s).
  - **Reply language:** stated to the model in every message. After a search in Azerbaijani it sometimes went on in Azerbaijani. Card names are left out when the language is worked out: "Qarabağ" made English questions look Azerbaijani.
  - **Comparisons:** each card's evidence is gathered separately. The model writes the table as JSON, and each row appears as soon as it is written (held to a schema since the review below). A cell that cites no source of its own card, or only says "not stated", shows the fixed "Not found in the uploaded data".
  - **History:** only turns that got a reply, and never a declined one. A stopped or failed question may not have been screened, and flagged text must not reach the model through the history.
  - **Outcome:** "Asked which product" is counted apart from "not found". It takes color slot 6 (green, `#008a17` light, `#0aac23` dark); the validator passed all six in both modes.
- **Results** —
  - **`scripts/check_answers.py`** (22 dev cases and 17 conversations, 52 replies a run): 156 of 156 on the committed code, over 3 runs. The run before it gave 154: one missed fact, and one question about the weather answered with a fact about the card discussed before, which a prompt line fixed (12 of 12 since). These cases were tuned on; the holdout run is on Day 6.
  - **Time to first words, median:** answered at once 1.3 s, asked which product 1.4 s, listed cards 2.0 s, compared cards 2.5 s, searched again 2.7 s, picker comparison 1.2 s. About three in four replies are answered at once.
  - **Tokens:** about 3,200 in and 80 out per reply, roughly $0.0004.
  - **Known variance:** a comparison of a single attribute was answered in prose instead of a table in 3 of 30 runs, correctly and with citations.
- **Practice to keep or change** —
  - Check in the browser as well as by script. The script skipped tables in its language check, and the browser showed an English comparison written in Russian.
  - When a rule must always hold, decide it in code and leave the model the judgement.
  - A failed label check can be the label: two correct answers cited FAQ entries the labels had missed. With them added, dense search finds 13 dev cases, not 12.
- **Follow-up** —
  - **Day 5:** compare with reasoning on, through the Responses API.
  - **The site contradicts itself:** some summaries say a grace period of "60 months" where the tariffs say 60 days. A comparison then shows both values, each cited.

## 2026-12-22 — Review of Day 4, checkpoint 2: failure cases, load, and lost rows

- **Context and evidence** — Before checkpoint 3, checkpoint 2 was reviewed like Day 3: the code read critically, then failure cases run against a separate copy of the services, so no test question was stored. The checks covered:
  - 17 conversations at once: place names, typed answers to "which card?", prompt injection, a card that does not exist, five cards, a flagged question, 2,000 characters of card numbers;
  - 25 people with a follow-up each, Stop in the middle of a table, and 80 comparisons read cell by cell.
- **Decision or observation** —
  - **Fixed, serious:**
    - **ten answers at once blocked every other one.** Each request kept its database connection while its answer streamed, and needed more to search. With 17 conversations at once, most answers failed after 30 s. This dates from Day 3; the second search of a follow-up made it easier to reach. The connection is now returned before streaming, and a test holds that;
    - **passages with a Unicode line separator broke the answer.** 13 passages (cash loan, Western Union, deposit safe box) hold one, and the API's reader took it for the end of the event, so every question that retrieved one failed. Also from Day 3. The separators are now escaped in the stream.
  - **Fixed:**
    - about 1% of comparison rows were malformed JSON and disappeared without a word. The model now writes to a JSON schema with a field per card;
    - five cards could not be compared: the limit of four dropped one silently, and every row was then refused. The limit is five, the number of ABB's credit cards, and more are refused openly;
    - English questions with an Azerbaijani place or person ("the Nərimanov branch") were answered in Azerbaijani;
    - a question whose card numbers were replaced by longer markers could pass 2,000 characters and fail;
    - "which has the lower rate?" after a comparison was met with "which card do you mean?";
    - "maximum" counted as naming TamKart Max;
    - a database outage in the middle of an answer now gives its reason;
    - a reply cut off at the token limit is logged, and the limit is 2,500 tokens instead of 1,500;
    - the operator's table shows which products were offered.
  - **Held up:** injected options and instructions are refused; a declined question never enters the history; a stopped table keeps its rows; "the second one" and "both" are understood; unknown and repeated cards are refused; migration 0004 goes down and up.
- **Results** —
  - **Load:** 25 people, 50 questions, none failed, median 2.5 s.
  - **Comparisons:** no lost row in 740. Of 460 cells checked, one cited another passage of the right card than the one holding its number.
  - **Answers:** 180 of 180 expected replies on the committed code, over 3 runs of the 22 dev cases and 21 conversations. The runs during the review gave 176 to 178, each miss traced: some were the model, some the labels or the language check. These cases were tuned on.
- **Practice to keep or change** — Test with several people at once: every earlier check asked one question at a time or stayed under the pool's size. Look at what a parser drops, not only at what it returns.
- **Follow-up** — Day 5: count cells whose number is not in the cited passage as part of citation accuracy. Day 6: repeat the load check on the hosted app.

## 2026-12-22 — Location questions: the model recognises them, code answers them

- **Context and evidence** — "Which ATM is nearest?" is among the most common questions to a bank, and a passage search cannot answer it: it returns some ATMs, without distances. The export holds 1,300 points, all with coordinates.
- **Decision or observation** —
  - **The answer model only fills in a form:** kind, features, area, near me. Code finds the places and writes the reply. The model would add nothing to addresses and distances, and distances to five known ATMs would tell OpenAI where the user is. It is also faster: one model call.
  - **A shared position is used once.** It is not stored, logged or sent to OpenAI; the model is told only that it was shared. The list of places near the user is shown but not stored either, for the same reason. Tests check the database row, the logs and the prompt for it.
  - **Areas come from the bank's own addresses,** in three languages and without their special letters. One name can be a district, a station and a street in ten towns, so what the person says decides ("metrosu", "küçəsi"); otherwise a district or town comes first, then a station, a landmark, and a street. The position is the median of the points there.
  - **A station the bank does not mention is not guessed:** the reply asks for another place.
  - **Honest lists:** when an area has no such place, the reply says so before showing the closest; when the data does not record a feature for that kind, it names the feature.
  - **Settled in code:** a question about a price ("what does a safe box cost there?") is not a location question. The prompt alone sent it to the map 3 times of 3.
- **Results** —
  - **Areas:** of 65 names whose position is known, all 12 districts and every regional town land in the right place. Wrong or missing: "Avtovağzal" (finds Naxçıvan's bus station) and Bakmil, which the bank's data does not mention.
  - **Distances** match an independent SQL calculation to the metre.
  - **Data finding:** six ASAN branches open on Saturday lack the site's weekend label, so hours are read as well.
  - **Time to first words:** about 1.6 s.
  - **Answers:** `scripts/check_answers.py`: 216 of 216 replies as expected over 3 runs (22 dev cases, 30 conversations), on cases that were tuned on. 25 people asking at once: none failed.
  - **Comparisons, found on the way:** an Azerbaijani comparison once called Platinum's yearly fee "not found": the Azerbaijani page labels it "Komissiya", the English one "Service fee". Azerbaijani comparisons now read the English page too (16 of 16 since).
- **Practice to keep or change** — Ask what a stored or forwarded result gives away, not only the input. The position was easy to leave out; the list of nearest ATMs says almost the same.
- **Follow-up** — Day 6: geolocation needs HTTPS, which Cloud Run provides; check it on the hosted app.

## 2026-12-22 — Four problems found while demonstrating Day 4

- **Context and evidence** — A live walk through every feature showed four wrong results that the checks had passed. Each cause was measured before anything was changed.
- **Decision or observation** —
  - **"Nearest to me" listed Yasamal,** the area of the question before. The prompt told the model to keep the rest of an earlier request, without an exception for the user's own position. The exception is now in the prompt, and code drops an area that the question does not name itself when it asks about "me".
  - **Branches "open on weekends" with weekday hours only.** The language versions disagree: 8 of 87 branches and departments have other hours in English, and 3 leave out Saturday. The list filtered on the Azerbaijani entry and showed the English one. When the times differ, the Azerbaijani hours are now shown and cited, with translated day names and a note of what the other page says.
  - **"Price: 5 years" for TamKart Max,** in 11 of 24 repeated tables. The bank publishes no price for it, and its English tariffs hold the vague line "Terms: 5 years". A cell was only checked for citing its own card. A price or fee must now contain an amount, a percentage or "free", and an interest rate a percentage.
  - **"SWIFT kodu" did not find the SWIFT code.** Keyword search ranked it 1st and dense search below 400th; rank fusion rewards passages both find, so eight mediocre ones came before it. The three best keyword matches in the question's language now always have a place, and lead when the question has at most two search terms.
- **Results** —
  - **Price cell:** "Not found in the uploaded data" in 16 of 16 tables, and no correct value dropped in 1,295 cells.
  - **Short lookups:** 14 of 17 found, from 9; the 22 dev cases stay at 22. Reserving 1, 2 or 3 matches found 11, 12 and 14.
  - **Answers:** 232 of 234 expected replies over 3 runs (22 dev cases, 34 conversations). Neither miss concerns the four fixes: a five-card table left out the interest rate, and "how long is it valid?" got "which card?" although one card had been discussed.
- **Practice to keep or change** — A citation shows where a value comes from, not that it answers the question: check the kind of value too. Walk through the product as a user would; three of these four needed two features together.
- **Follow-up** — Day 5: words typed without their Azerbaijani letters ("voen") do not match in keyword search. Folding the letters in the index would fix it, and needs its own measurement.

## 2026-12-22 — Accounts: Firebase for sign-in, ownership and roles in the API

- **Context and evidence** — The hosted app needs a way to protect indexing and everyone's questions, and people should find their conversations on another device. The brief's main path, upload then chat, must work without an account.
- **Decision or observation** —
  - **Firebase only signs people in.** Who owns a conversation and who is an operator is decided in the API, from the account ID in a checked token. Tokens are checked with Google's public keys, so the server needs no Firebase secret or service account.
  - **Guests are owners too.** A guest ID is a random UUID made in the browser. It gives access by itself, so the server refuses any other format and stores only its hash.
  - **An invalid token is refused, not read as a guest;** otherwise an expired session would write to the wrong owner.
  - **The handover works once,** in one transaction. A second claim, by anyone, moves nothing.
  - **Another person's conversation answers 404,** the same as one that does not exist, for operators too. Operators read questions in their own table.
  - **Uploads stay open** for a file that is already indexed. For anyone but an operator, the RAG service looks the file up before parsing it and refuses a new one.
  - **`safety_identifier`** now names the account or guest instead of the conversation.
- **Results** —
  - **Tests:** 37 new, with tokens signed by a key made in the tests: forged, expired, for another project, unsigned, wrong algorithm; every pairing of owner and visitor; the handover; both roles; and running without accounts.
  - **Free plan:** Firebase's current documentation limits it to 3,000 daily active users for Google and email sign-in; older pages state more.
  - **Real sign-in, in Chrome:** a guest's conversation moved to a Google account, the guest ID was retired, and no email is in the database.
  - **Found in that check:** a refused upload replaced the working dataset in the browser. The earlier one is now put back.
  - **Page weight:** guests download 80 kB; Firebase adds 35 kB when sign-in opens.
- **Practice to keep or change** — Tests ignore the developer's `.env`. Adding the Firebase settings there would otherwise have changed what the tests check.
- **Follow-up** — Day 6: usage limits per IP address and account, since a guest ID can be replaced by clearing the browser's storage; `/api/search` stays open until then. Add the hosted address to Firebase's authorized domains.

## 2026-12-22 — Review of Days 1 to 4b before Day 5

- **Context and evidence** — Everything so far was checked again: a fresh clone through every CI step, a clean Docker start without `.env`, a scan of all commits for keys, dependency audits, the brief line by line, the answers with the real model, 25 people at once, and the failure conversations with accounts on.
- **Decision or observation** —
  - **Held up:** the clone passes; a stack without accounts is healthy in 48 s and answers from a small export; no key or email is in 43 commits; the npm audit is clean; every requirement of the brief is met.
  - **Fixed:**
    - the page sent no protective headers, which matters since it has a sign-in: it can no longer be framed by another site, and private responses are not cached. Built files are cached for a year and the page is always checked, so a release never mixes old and new files;
    - a comparison that names no attribute sometimes lacked the interest rate (2 of 9 five-card runs today). Code now names eight standard rows and leaves out those no card has a value for;
    - when the handover after sign-in failed, the page still showed a guest. It now shows the account and tries the handover again on the next visit.
  - **Known and accepted:** Pillow 13.0.0 has CVE-2026-137940, without a fixed release. Only the scraper uses it, through pdfplumber. (At the time it was in no Docker image; the `refresh` image of Day 5 contains it. That container accepts no connections and reads PDFs from the bank's own site.)
- **Results** — 24 of 24 comparisons as expected after the change, and no row lost in 480; the full run just before it gave 233 of 234. 25 people, 50 questions: none failed, median 2.6 s.
- **Follow-up** —
  - Day 6: a full content security policy, tested with the hosted sign-in; update Pillow when a fix is out.
  - "Thanks!" is answered with "the uploaded data doesn't contain an answer". Harmless, but unfriendly.

## 2026-12-22 — Refresh from ABB: a worker that asks for work, and a guard against a bad crawl

- **Context and evidence** — The roadmap asks for a refresh that runs in the background, reports progress, is not started twice, and never harms the data in use. A crawl takes 25 minutes to over an hour, depending on how fast the bank's site answers.
- **Decision or observation** —
  - **The crawl runs in its own container.** It asks the RAG service for work over HTTP and hands back the export, so it needs no database access and nothing connects to it. On Cloud Run the same command becomes a job.
  - **One at a time, held by the database:** a unique index allows one active job, so two clicks at once still start one.
  - **A silent worker is a failed refresh.** The worker reports every few seconds; after two minutes without a report the job is marked failed.
  - **A crawl that lost much is refused.** The new export must hold at least 80% of the current pages, and of the branches and ATMs. Otherwise a site outage would replace good data with little.
  - **The export of each snapshot is kept,** compressed, so the page can fetch the current one, and a visitor needs no file.
- **Results** —
  - **Interrupted, in the browser:** the worker was killed during a crawl. After two minutes the page said that the refresh failed and the data in use had not changed; an earlier conversation's citation still opened.
  - **The database was restarted during a crawl:** the refresh carried on.
  - **Complete, in the browser:** 52 minutes from click to ready, for 3,559 pages, 142 documents and 3,893 branches and ATMs. 19,265 of 19,633 passages reused their embeddings; 368 texts were embedded. The page offered the new data; one click made it the data for new chats. An earlier conversation still cites the text saved on 20 December, and a new one cites the text of 22 December.
- **Practice to keep or change** — Judge a crawl by comparing it with the last good one, not only by whether it ended without an error.
- **Follow-up** — Day 6: run it as a Cloud Run Job.

## 2026-12-22 — Hybrid search and gpt-6-luna stay, now with measurements

- **Context and evidence** — Both were chosen on early evidence. `scripts/compare.py` answered the 22 dev cases with each option, everything else fixed, on the frozen snapshot, in shuffled order side by side. gpt-6.1-terra graded the answers against the expected facts without being told which option wrote them. Full records: [retrieval](./eval/results/2026-12-22-retrieval.json), [models](./eval/results/2026-12-22-models.json).
- **Decision or observation** —

  | Search (66 answers each) | Evidence in top 5 | Evidence seen | Evidence cited | Correct | First words, median | Tokens in |
  |---|---|---|---|---|---|---|
  | Dense only | 33 | 42 | 47 | 50 | 1.2 s | 3,208 |
  | **Hybrid** | 45 | 66 | 66 | 64 | 1.5 s | 3,078 |

  | Model (44 answers each) | Correct | First words, median | 90th percentile | Cost of 1,000 answers |
  |---|---|---|---|---|
  | **gpt-6-luna** | 44 | 1.2 s | 2.3 s | $0.32 |
  | gpt-6-luna, low reasoning | 44 | 1.0 s | 2.3 s | $0.34 |
  | gpt-5.4-mini | 40 | 1.4 s | 1.9 s | $2.29 |
  | gpt-6.1-terra | 44 | 1.8 s | 2.7 s | $3.05 |
  | gpt-6.2-sol, low reasoning | 44 | 1.3 s | 1.5 s | $6.27 |

  - **Hybrid stays the default.** Dense search gives 14 more wrong answers of 66 and saves 0.3 s. Both hybrid misses are mortgage questions, where the answer added a second value next to the right one.
  - **gpt-6-luna stays the default.** Models at 7 to 20 times the price got no more right. One or two answers of 44 are within chance.
  - **Repeats differ a little.** These numbers are from the recorded run. The run before it, an hour earlier (commit 2076ffa), gave hybrid 66 and dense 48.
- **One failure looked into** — "Bankın VÖEN-i nədir?" (the bank's tax number). Dense search does not have the passage in its first 50: the nearest are ATMs with "CNV" or "YEV" in their names, as an abbreviation carries little meaning to compare. The bank's details row matches the word exactly, and hybrid search ranks it third. SWIFT code, head office and welcome bonus fail the same way.
- **What to keep in mind when reading this** —
  - **The dev cases were tuned on,** for hybrid search and for the prompt with gpt-6-luna. That favours both; the `holdout` cases on Day 6 are the fair test.
  - **Three expected answers were reworded after a first run,** because they asked for more than the question did: a postcode, a POS terminal in a question about ATMs, and one definition of an eSIM. With the original wording, the earlier run gave hybrid 61 of 66 and dense 45, and the models 38 to 42 of 44, gpt-6-luna 40.
  - **Reasoning went through another API** (Responses), so its shorter wait may come from the API and not from the reasoning.
- **Found on the way** — Under the first run, 12 dense answers failed with "database unavailable". PostgreSQL's parallel searches share memory, and Docker gives a container 64 MB, which ran out with eight people searching at once. Compose now gives it 256 MB; there were no failures after that.
- **In Langfuse** — The recorded run is there as 16 experiments with a trace per answer. The traces of the question above show the difference at a glance: with dense search none of the eight sources holds the answer, with hybrid the third does. Only the evaluation sends text there, and only the labeled questions; the app does not. (The record of the models says "a732cf8-dirty": the only change was the results file written a minute before. The script no longer counts it.)
- **No re-ranker** — Decided with the user: the planned trial of `BAAI/bge-reranker-v2-m3` is dropped. A re-ranker improves the order of what search found, and here the answer model already sees the evidence every time and answers correctly, though it is in the top five only 45 times of 66. It would add a 2.3 GB model, more memory and a wait to every question, for nothing these cases could show.
- **Follow-up** — Day 6: the `holdout` cases, and the shared memory of Cloud SQL. Reconsider a re-ranker only if those cases show evidence that search found but ranked below the eight passages the model sees.

## 2026-12-22 — Azerbaijani typed without its own letters

- **Context and evidence** — Many people write "Bankin VOEN-i nedir?". The ten Azerbaijani dev questions, typed that way, reached their evidence 6 times of 10, against 10 of 10 as written.
- **Decision or observation** — The keyword index and the question are both compared without ç, ə, ğ, ı, ö, ş and ü. Migration 0005 rewrites the index of existing snapshots; embeddings are untouched.
- **Results** — 9 of 10 without the letters. As written, all 19 single dev questions still find their evidence, with 14 instead of 13 in the top five. The one still missed asks for the longest mortgage term.
- **Practice to keep or change** — One question seemed lost by the change: "UPT ilə neçə ölkəyə pul göndərmək olar?". The same sentence had come first from the bank's other UPT page, which the label did not list. Look at what replaced a missing passage before calling it a loss. The label now lists both pages.

## 2026-12-22 — Traces and metrics that never hold what was said

- **Context and evidence** — When an answer is slow or wrong, the operator needs to see which step was. The rule from Day 2 stands: operational data holds no conversation text.
- **Decision or observation** —
  - **One trace per question, across both services:** moderation, embedding, keyword and dense search, each model call and tool. Each stored question keeps its trace ID. Indexing a snapshot has a trace too.
  - **Only names, counts, times and passage IDs.** An error is recorded by its kind, because its message could quote the question.
  - **Any OpenTelemetry receiver:** set `OTEL_EXPORTER_OTLP_ENDPOINT`. Without it nothing is sent.
  - **Metrics on a port of their own** (9100 in each container), which is not published. Requests are counted by route pattern, never by address, which would make a new series for every conversation.
- **Results** — Tests check the steps and their order, and that the question, the answer, the search words and a shared position appear nowhere in the spans. Checked live with a local receiver: an answer, a comparison and a stopped answer.
- **Practice to keep or change** — A stream leaves its context at every `yield`, so the steps of an answer are given their parent by hand.
- **Follow-up** — Day 6: send them to Google Cloud and find the trace of a question asked on the hosted app.

## 2026-12-22 — Review of Day 5 before Day 6

- **Context and evidence** — The Day 5 code was read again line by line, and everything before it was checked for damage: a fresh clone through the CI steps, a clean Docker start without `.env`, a scan of all commits for keys, dependency audits, the answers with the real model, 25 people at once, and the failure conversations.
- **Decision or observation** —
  - **Held up:** 234 of 234 replies as expected over three runs; 50 questions from 25 people at once, none failed, median 3.2 s; every value in 400 comparison cells is in its cited source; no key in 51 commits; healthy without `.env` in 67 s, image builds included.
  - **Fixed:**
    - traces held the visitor's address and browser, which the web instrumentation adds by itself, against our own rule. Both are emptied now. No receiver had been configured, so none had been sent anywhere;
    - a wrong file (not JSON, or refused by the server) hid or replaced the working dataset in the browser. The earlier fix covered one kind of refusal; now the working dataset always returns;
    - the finished crawl was handed over in a single try. A restart at that moment would have thrown away up to an hour of crawling. The worker now tries for about two minutes;
    - a service that crashed stayed down. Compose now restarts it;
    - several pages watching a refresh could count its end more than once in the metrics.
  - **Known and accepted:** Pillow 13.0.0 still has no fixed release.
- **Practice to keep or change** — Test what a library adds, not only what our code writes: the trace test looked for the question's text and missed the address beside it.
- **Follow-up** — Whether GitHub's own CI run passes was not visible from here (the repository is private); its steps pass locally.

## 2026-12-22 — Host on Cloud Run and Neon, for free

- **Context and evidence** — The user asked for current prices and free options. Cloud SQL, the original plan, is billed around the clock: about $9 a month for its smallest shared machine and $27 for the next. Read on the providers' pages on 2026-12-22: Cloud Run gives 180,000 vCPU-seconds and 2 million requests a month free, Neon 1 GB and 100 compute hours. Supabase gives 500 MB and pauses after a week; Render's free machine has 0.1 CPU and no private services; Hugging Face asks a paid plan for Docker.
- **Decision or observation** — Decided with the user: Cloud Run and Neon. PostgreSQL stays PostgreSQL, so moving to Cloud SQL would mean another connection string.
- **What had to change for it** —
  - **Room:** a snapshot takes about 230 MB. With `RAG_KEEP_SNAPSHOTS` older ones are retired when a new one is published: the passages that answers cited stay, so every citation still opens, and the rest goes. Rehearsed with four full snapshots: the database levels off at 727 MB.
  - **Usage limits** by address, by person and in total, counted in the database. The address is stored as a keyed hash for two days. Thirty requests at once against a limit of seven let exactly seven through.
  - **The refresh is a job** that a click starts, as a waiting worker would use up the free hours.
  - **Identity tokens** between the services, since the RAG service is private. No key is stored for them.
  - **One RAG instance that keeps its CPU:** indexing goes on after the request, and a second instance would mark it as interrupted.
- **Results** — The deployment scripts were tried against a throwaway database whose owner is no superuser, as on Neon, and a stand-in for `gcloud`: they can be repeated, no secret is on a command line, and neither service can read the other's tables.
- **Follow-up** — Not measured yet: search speed on Neon, and the first question after a quiet period, when both have to wake up. If it is too slow, Cloud SQL.

## 2026-12-22 — No public hosting after all

- **Context and evidence** — Google Cloud asks for a card and placed a $50 hold on it, which the user declined. The brief asks for a Docker image, a walkthrough and a live demo. The best host found without a card is Render's free plan: 0.1 CPU and 512 MB. The app was run within these limits on the Mac: it fits in memory (251 MB), but the first words take 5 to 6 seconds, the very first answer 12, and waking up about two minutes.
- **Decision or observation** — Decided with the user: the demo runs from the Mac. This replaces the entry "Host on Cloud Run and Neon, for free". The usage limits and the retirement of old snapshots stay, off by default. The deployment scripts stay as an option that has not been tried.
- **Practice to keep or change** — Try the limits of a platform locally before signing up for it: `docker run --cpus 0.1 --memory 512m` answered the question in a few minutes.

## 2026-12-22 — How good are the answers? Measured on questions nothing was tuned on

- **Context and evidence** — The 9 cases reserved for the end were run: 21 of 45 answers correct, against 64 to 66 of 66 on the cases used for tuning. Two of the 9 labels asked for more than the question did, which makes it about 31 of 45. Three questions failed for a real reason: search ranked the right passage below the eight the model sees.
- **Decision or observation** —
  - **22 cases written by hand were too few, and too much like what the author had in mind.** `scripts/make_cases.py` lets chance pick passages, has a model write what a customer could ask about them, and has a second call check each question. That gave 120: 60 for tuning, and 60 whose questions and answers nobody reads, only their scores.
  - **The result to quote is that of the 60 unseen questions,** three answers each:

    | | Answers | Share |
    |---|---|---|
    | Every expected fact | 149 | 83% |
    | A part missing | 9 | 5% |
    | The right value and another one | 4 | 2% |
    | "Not in the data", though it is | 6 | 3% |
    | Wrong | 12 | 7% |

  - **The grader now tells these apart.** Leaving out a detail and stating something false are not the same mistake.
- **Tried, and not worth it** (on the 60 tuning questions, 120 answers each) —

  | | Right passage seen | Correct |
  |---|---|---|
  | **As shipped: 8 passages, small embedding model** | 88 | 87 |
  | 16 passages | 94 | 92 |
  | Large embedding model, 8 passages | 94 | 90 |
  | Large embedding model, 16 passages | 108 | 95 |

  - 16 passages lost 6 of 234 replies in the conversations, one follow-up every time, and cost half as much again.
  - The large model finds more, above all for English questions about pages that exist only in Azerbaijani, but the answers improve within chance. Every snapshot would have to be embedded again.
  - Reserved places for the best matches by meaning, as keyword matches have, changed nothing.
- **What goes wrong most** — ABB's own pages disagree (DigiDeposit "up to 18 months" on one and 36 on another; two maximum mortgage terms), old news and campaigns read like current offers, and English or Russian questions meet pages whose text is in Azerbaijani.
- **Practice to keep or change** — Keep a set nobody looks at from the first day, and let someone other than the author write it. The high scores of Days 4 and 5 compared options fairly, but said little about how good the answers are.
- **Follow-up** — Date the sources: prefer a product page over an old news item when they disagree.

## 2026-12-22 — A full content security policy

- **Decision or observation** — The page may load scripts only from itself and contact only its own API; with accounts, also what Firebase sign-in needs. Text from a crawled page or an answer that contained a script could neither run nor send anything away.
- **Results** — Checked in Chrome: a comparison and the sign-in form load without a violation, an injected script does not run, and a request to another site is blocked.
- **Found on the way** — A refresh test failed once in many runs. The time of a click came from the database's clock and was compared with the service's; Docker's clock can fall behind the Mac's. That is the likely cause, though the clocks agreed when looked at later. One clock is used now.

## 2026-12-24 — Review before the hand-in

- **Context and evidence** — The brief was read again line by line against the code, not against these documents, and every part was read by someone looking for faults.
- **Decision or observation** —
  - **Nothing required is missing.** Three points rest on a reading of ours: tender notices are left out, each service has an image of its own, and the chart shows how questions ended, not what they were about.
  - **Fixed in the services:**
    - a question with an IBAN's shape and the letter "İ" ("Kart AZ21 İstanbulda …") ended in an error 500 and was not stored: ignoring case, `[A-Z]` also takes "İ";
    - questions shared the token budget of the indexing, and could wait a minute behind a full index. They now have their own;
    - a refresh that had lost every branch would have been accepted, as 2,800 ATM entries hid it in the total. Branches, ATMs and terminals are now also counted on their own;
    - the database container did not restart after a crash, as the others do.
  - **Fixed in the scraper:** one damaged PDF page, or a list in a new shape, ended the whole crawl; the sitemap, `robots.txt` and the runtime sources were tried only once; a widget whose data changed shape was not counted as empty; paragraphs inside one table cell were joined without a space.
  - **Fixed in the page:** trying a file that is then refused cleared the chat; one failed click emptied the list of conversations; the question list stopped at 100 rows and numbered sources differently from the answer; the card pickers always gave an English table; places were counted once per language (3,894 instead of 1,302). A `.json.gz` export can now be uploaded as it is.
  - **Left as it is:** `passages.product_id` is never filled, but its index is the one that finds a snapshot's passages.
- **Results** — Each code fix in the services and the scraper has a test. The page had none; storage, the event reader, paging and citation numbers now do. On 14 saved pages of the bank the scraper's output is the same as before.
- **Practice to keep or change** — A regular expression that ignores case follows Unicode, not the alphabet one has in mind. Test text checks with "İ", "ı" and "ə".
- **Follow-up** — Run a complete refresh before relying on new data.

## Entry template

### YYYY-MM-DD — Short decision or lesson

- **Context and evidence** — What prompted the entry? Link the case, commit, or experiment if available.
- **Decision or observation** — What did we choose, or what actually happened? Include the conditions that mattered.
- **Practice to keep or change** — What should we repeat, avoid, or try next, and why?
- **Follow-up** — How will we verify the effect? Link the result or superseded decision when available.
