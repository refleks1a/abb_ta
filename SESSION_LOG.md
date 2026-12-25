# Session log

Read the newest dated entry when resuming work. At the end of a session, add a handoff above the previous one using the template below. Link any lasting design change to the [decision log](./DECISION_LOG.md) and update the [roadmap](./ROADMAP.md) when a milestone passes its acceptance check.

## 2026-12-24 — Day 7: checked against the brief, and what that found was fixed

- **Resume here.** Rehearse with [DEMO.md](./DEMO.md), try a Google sign-in once, look at the CI run on GitHub, and hand the project to HR.
- **Work completed.** Every requirement of the brief was compared with the code; none is missing. The fixes are in the [decision log](./DECISION_LOG.md) entry "Review before the hand-in". The page has its first automated tests (Vitest), also in CI. README, architecture record and the other documents were brought up to date.
- **Results.** **Tests:** 392 for the services and the scraper, 15 for the page.
- **Open items.**
  - The page's own text is English only, though answers come in three languages.
  - `answering.py` is long; the location part could move to a module of its own.
  - A crawl of the live site has not been repeated since the scraper's fixes. On 14 saved pages its output is unchanged.

## 2026-12-22 — Day 6: no hosting, a fair measurement, a clean install

- **Resume here.** Day 7: rehearse with [DEMO.md](./DEMO.md), check every point of the brief once more, and prepare what goes to HR. A reviewer finds the data in `data/abb-2026-12-20.json.gz`; the README says how to use it.
- **Work completed.** Usage limits and the retirement of old snapshots (both off by default), deployment scripts for Cloud Run and Neon (never run on the real services), a full content security policy, `scripts/make_cases.py` with 120 generated questions, the grader's kinds of mistakes, the demo script. **Tests:** 380.
- **Decisions.** See the [decision log](./DECISION_LOG.md): the demo runs from the user's Mac; 8 passages and the small embedding model stay.
- **Results.** On 60 unseen questions: 83% of answers fully right, 7% wrong. The Day 6 acceptance passed on a clean install.
- **Open items.** With the new security policy, a fresh Google sign-in has to be tried once by the user.

## 2026-12-22 — Day 5: refresh, measured choices, traces

- **Resume here.** Day 6: deploy to Cloud Run with Cloud SQL. It needs the user's Google Cloud project and their agreement to its costs. Then usage limits, the hosted checks and the `holdout` cases.
- **Work completed.**
  - **Refresh from ABB:** `refresh.py` and its routes in the RAG service, the worker `abb-refresh` in its own container, `Refresh.tsx`. Migration 0004.
  - **Comparisons:** `scripts/compare.py`, shown in Langfuse by `scripts/langfuse_report.py`; results in `eval/results/`.
  - **Traces and metrics:** `telemetry.py` in both services.
  - **Keyword search without Azerbaijani's own letters.** Migration 0005.
  - **Tests:** 354 (36 new), after a review that fixed five problems (see the decision log).
- **Decisions.** See the [decision log](./DECISION_LOG.md): hybrid search and gpt-6-luna stay; no re-ranker (decided with the user).
- **Results.** The Day 5 acceptance passed; details in the roadmap.
- **Failures and recovery.** With eight searches at once PostgreSQL ran out of shared memory. Compose now gives it 256 MB.
- **Open items.**
  - The user's Langfuse keys are in the local `.env`, not in Git.
  - The local database holds four older snapshots and two failed ones next to the current one; removing them needs the user's agreement.
  - The bank's pages give two longest mortgage terms, 25 years in the calculator and 30 years in the text, and answers sometimes state both.

## 2026-12-22 — Day 4b: accounts with guest mode, checked with a real sign-in

- **Resume here.** Day 5: "Refresh from ABB", the retrieval comparison, OpenTelemetry and Prometheus. The second-browser check passed (Safari), and a review of everything so far is in the decision log.
- **Work completed.**
  - **Firebase:** project `abb-assistant` (free plan) with Google and Email/Password sign-in, set up in the user's console with their agreement. Its public config and the operator's account ID are in the local `.env`, not in Git.
  - **API:** `identity.py` (tokens, guests, roles), `routes/accounts.py`, migration 0005 (`owner`, `claimed_guests`), and owner checks on every conversation.
  - **RAG service:** `reuse_only` on uploads.
  - **Frontend:** `SignIn.tsx`, `Account.tsx`, `MyConversations.tsx`, `session.ts`, `firebase.ts` (its own chunk). `Chat.tsx` was split into `turns.ts` and `TurnView.tsx`.
  - **Tests:** 318 (37 new).
- **Decisions.** See the [decision log](./DECISION_LOG.md): accounts.
- **Failures and recovery.** A refused upload replaced the working dataset in the browser; found in the acceptance check and fixed.
- **Open items.**
  - `scripts/check_retrieval.py` still works with accounts on, because `/api/search` is open until the usage limits of Day 6.
  - Conversations from before accounts have no owner; only an operator's table shows them.

## 2026-12-22 — Four fixes after a live demonstration

- **Resume here.** As in the entry below: Day 4b needs the user's Firebase project; Day 5 does not.
- **Work completed.** The four fixes in the decision log entry "Four problems found while demonstrating Day 4": `hours.py`, the kind-of-value check in `comparison.py`, reserved keyword matches in `retrieval.py`, and "near me" in `answering.py`. Tests: 281 (22 new). Conversations: 34 (4 new).
- **Results.** 232 of 234 expected replies over 3 runs (22 dev cases, 34 conversations). Neither miss concerns the four fixes: a five-card table left out the interest rate, and "how long is it valid?" got "which card?" although one card had been discussed.
- **Open items.**
  - Keyword search does not match words typed without their Azerbaijani letters ("voen"); Day 5.
  - The demonstration left 16 questions in the local database.
  - "Which card?" is sometimes asked when only one card was discussed (1 of 3 runs).

## 2026-12-22 — Day 4 passed; branches and ATMs by area or shared location

- **Resume here.** Day 4b, accounts with guest mode (Firebase); the plan is in the roadmap. It needs the user to create a Firebase project, turn on Google and email sign-in, and send the web config. Day 5 (refresh and experiments) does not depend on it.
- **Work completed.**
  - **RAG service:** `places.py` (areas, filters, ranking), `place_replies.py` (the wording in three languages), the `find_service_points` tool.
  - **Contracts and API:** `location` on questions, the `places` event, the reply types `places` and `location_request`; nothing about a shared position is stored.
  - **Frontend:** `PlacesList.tsx`, `ShareLocation.tsx`; the outcome "Asked back" covers both kinds of question back.
  - **Evaluation:** 9 location conversations (30 conversations in all). **Tests:** 259 (49 new).
- **Decisions.** See the [decision log](./DECISION_LOG.md): location questions.
- **Results.** The whole Day 4 acceptance passed. `scripts/check_answers.py`: 216 of 216 replies as expected over 3 runs (22 dev cases, 30 conversations), on cases that were tuned on. 25 people asking at once: none failed.
- **Housekeeping.** The 17 test questions were deleted from the local database at the user's request; it now holds none.
- **Open items.**
  - "Avtovağzal" finds Naxçıvan's bus station, the only one the bank's data mentions.
  - Distances are straight lines, not walking routes; the page says so.

## 2026-12-22 — Review of Day 4, checkpoint 2: 11 fixes, two of them serious

- **Resume here.** Day 4, checkpoint 3 (location), as in the entry below.
- **Work completed.** The fixes listed in the decision log entry "Review of Day 4, checkpoint 2". Tests: 210 (15 new). Four conversations were added to the evaluation, and two labels gained a second passage that states the same fact.
- **Results.** 25 people asking at once: none failed. The real model gave 180 of 180 expected replies over 3 runs, on cases that were tuned on.
- **Failures and recovery.** The two serious problems, connections held while streaming and Unicode line separators, date from Day 3. The Day 3 review asked one question at a time and did not meet them.
- **Open items.**
  - One comparison cell in 460 cited the wrong passage of the right card (Day 5 measures this).
  - The test questions in the local database are unchanged: 17, waiting for the user's decision.

## 2026-12-22 — Day 4, checkpoint 2 done: follow-ups, "which card?", and card comparisons

- **Resume here.** Day 4, checkpoint 3 (location): add `find_service_points` to the tools in `prompts.py` and `answering.py`, answering from `rag.service_points`. The design is in the roadmap's Day 4 and the architecture record. Then run the roadmap's Day 4 acceptance check. Snapshot `87e0ee80…` is still the one in use.
- **Work completed.**
  - **Contracts:** `PastTurn`, `ReplyType`, `ToolStep`, the `comparison` and `row` events, `compare` on questions, `CardList`, the `clarified` outcome.
  - **RAG service:**
    - `answer_model.py` (OpenAI client with tool calls), `prompts.py` (prompt version 3 and the tools), `cards.py` (the card list, from page URLs), `comparison.py` (evidence per card, checked rows);
    - `answering.py` rewritten around the tool loop;
    - `GET /v1/snapshots/{id}/cards`;
    - settings `RAG_ANSWER_REASONING_EFFORT` (`none`) and `RAG_ANSWER_FOLLOWUP_PASSAGES` (4).
  - **API:** migration 0004 (`reply_type`, `options`, `comparison`); the last three turns sent with each question; tool steps kept in `timings`; the last search in `resolved_query`.
  - **Frontend:** `ComparePicker.tsx`, `ComparisonTable.tsx`, option buttons, a line for each step, the sixth chart series.
  - **Evaluation:** `eval/conversations.jsonl` (17 conversations) and `scripts/check_answers.py`.
  - **Tests:** 195 (41 new).
- **Decisions.** See the [decision log](./DECISION_LOG.md): the bounded tool loop.
- **Results.** 156 of 156 replies as expected over 3 runs, on cases that were tuned on. The conversation part of the Day 4 acceptance passed in Chrome.
- **Failures and recovery.**
  - **An English comparison came back in Russian,** seen only in Chrome: the comparison prompt did not state the language, and the script skipped tables. Both are fixed, and the case is now in the conversations.
  - **A duplicate index in migration 0004** was caught before it ran; migration 0001 already has it.
- **Open items.**
  - **Test questions in the local database:** 12 from this session's checks, one failed by design (unknown card IDs), and 5 from the last. They show in the chart.
  - **A comparison of one attribute** is sometimes answered in prose (3 of 30), correctly.
  - **Location questions** are answered from passages until checkpoint 3, without distances.

## 2026-12-22 — Day 4, checkpoint 1 done: hybrid search, a 31-case evaluation set, prompt version 2

- **Resume here.** Day 4, checkpoint 2 (conversation): the API sends the last 3 turns, and the answer model gets the tools (search again, list cards, ask which card, compare). The design and its measurements are in the [decision log](./DECISION_LOG.md); the plan's checkpoints are in the roadmap. Snapshot `87e0ee80…` is still the one in use.
- **Work completed.**
  - **Contracts:** `SearchMode`; `SearchRequest.mode` (hybrid by default) and `SearchResponse.mode`; `AnswerRequest.safety_identifier`.
  - **RAG service:**
    - `lexical.py`: query terms (endings stripped, prefix match, stopwords, "İ" lowered as PostgreSQL does), phrases, and the indexed document;
    - migration 0003: titles, headings, table row labels and FAQ questions at weight A, text at B;
    - `retrieval.py`: `hybrid()`, with per-language dense and keyword ranks, fusion, one copy per text, Azerbaijani versions of top hits; `nearest()` kept as the dense mode;
    - prompt version 2 (other-language facts named, disagreements shown); `safety_identifier` passed to OpenAI;
    - `language_of` recognises Azerbaijani typed without its letters;
    - settings `search_candidates_per_language` (40), `search_other_language_weight` (0.5), `search_sibling_hits` (2); uvicorn keep-alive 30 s.
  - **API:** idle RAG connections dropped after 20 s (below the RAG server's 30 s); the reason for a 502 is logged; `safety_identifier` is a hash of the conversation ID.
  - **Evaluation:** `eval/cases/day4.jsonl` adds 25 cases (31 in all: 22 dev, 9 holdout, 3 follow-ups); `scripts/check_retrieval.py` gains `--mode`, `--split` and follow-ups.
  - **Tests:** 154 (23 new): query terms and phrases, the Azerbaijani address of a page, keyword matches on word forms, Azerbaijani versions, one copy per text, the tie rule, the weight-A words, dense mode, `mode` forwarded, the safety identifier end to end.
- **Decisions.** See the [decision log](./DECISION_LOG.md): hybrid search, and the answer model deciding what it needs instead of a rewrite step.
- **Results.**
  - **Retrieval, dev cases:** hybrid 22 of 22, dense 12 of 22.
  - **Answers through the API:** the SWIFT code and the head office are answered with citations; the TamKart Max grace period is answered as 60 days, with the English summary's "24 months" pointed out.
  - **Chrome:** "What is the bank's SWIFT code?" answered "IBAZAZ2X" citing Requisites › Details.
- **Failures and recovery.**
  - **`setweight` rejected a bound parameter** (it takes PostgreSQL's one-byte `"char"`); the weight is now written in the SQL.
  - **The first hybrid run was worse than dense** at an other-language weight of 1.0: each language's best passage tied, and the top 8 held the same sections in three languages. Tuning on dev cases fixed it.
  - **One 502 (read timeout)** on the first searches after migration 0003 rewrote 79k rows twice, with a cold database cache. A cold restart of the RAG service later took 1.0 s for the first search.
  - **A holdout case was asked once through the chat** during the acceptance check (the English TamKart debit-side commission). It missed the Azerbaijani tariff row; nothing was tuned on it. It is recorded for Day 6.
- **Open items.**
  - **Azerbaijani versions follow the top 2 hits by rank;** whether tariff tables should come first is a Day 5 question.
  - **Positions do not always line up across languages** (the cash-loan FAQ has one item fewer in English), so a version found by position can be the neighbouring entry.
  - **The local database holds 6 snapshots** (1.25 GB for passages); old ones can be removed when no conversation uses them.

## 2026-12-21 — Day 3b passed: three guardrails and the "Recent questions" table

- **Resume here.** Day 4, checkpoint 1 (search quality): hybrid search, duplicate removal, and the cross-language plan, measured with `scripts/check_retrieval.py` (3 of 6 now, by design). Snapshot `87e0ee80…` is still the one in use.
- **Work completed.**
  - **Contracts:** `Redaction` and `Guardrail`; `MessageEvent` carries the stored question and its removals; `DoneEvent` carries `guardrail` and `replacement`; analytics adds `declined`, `Outcome` and `RecentQuestions`.
  - **RAG service:**
    - `guardrails.py`: fixed sentences in three languages, script-based language detection, the OpenAI moderator;
    - `answering.py`: moderation alongside retrieval, a declined `done`, the no-source replacement;
    - setting `RAG_MODERATION_MODEL`.
  - **API:**
    - `redaction.py` (Luhn and mod-97);
    - migration 0003 (`redactions`, `guardrail`, `model_answer`);
    - `GET /api/messages`; "declined" in analytics.
  - **Frontend:**
    - `Chat.tsx`: the removal warning, the swapped text, guardrail notes;
    - `RecentQuestions.tsx`, `SourcePanel.tsx` (shared), `outcomes.ts`;
    - the fifth chart series.
  - **Tests:** 131 (24 new): replacement and its language, declined and failed moderation, removals including look-alikes that fail the checks, and the table's order, paging, filters and limits.
- **Decisions.** See the [decision log](./DECISION_LOG.md): guardrails, and the Recent questions table. The architecture record gains an "Audience" note.
- **Results.** The [roadmap](./ROADMAP.md) Day 3b acceptance passed in Chrome.
- **Failures and recovery.**
  - **Test card number:** the first one, made up by hand, failed the Luhn check and was kept, as designed; the test used a valid one.
  - **Empty answer cell:** a stopped question with no text showed an empty cell; it now shows a dash.
  - **Test data:** the 11 acceptance questions (4 conversations) were deleted from the local database afterwards.
- **Open items.**
  - **Moderation wait:** up to about 0.5 s added when it is slower than the search (Day 5 measures it).

## 2026-12-21 — Review of Day 3: seven fixes; the brief is met, with three deliberate readings

- **Resume here.** Day 4, as in the entry below. The roadmap now adds duplicate removal and two retrieval misses to it.
- **Work completed.** Seven fixes, listed in the decision log entry "Review of Day 3". Tests: 107 (8 new).
- **Results.** Every bad upload, invalid request, off-topic and injected question, and outage gives a clear outcome. See the decision log for each case.
- **Open items.**
  - **Retrieval misses:** SWIFT code and head office (Day 4).
  - **Test questions in the local database:** the review's test questions (about 25, many failed or not found by design) are in the local database and show in the chart. A fresh deployment starts empty.

## 2026-12-21 — Day 3 passed; questions are answered from the snapshot, recorded and charted

- **Resume here.** Day 4 (see the roadmap), together with the cross-language plan: per-language candidate pools, hybrid search, question rewriting for follow-ups. Snapshot `87e0ee80…` is still the one in use.
- **Work completed.**
  - **Contracts:** `abb_contracts.chat` (questions, sources, stream events, conversations) and `abb_contracts.analytics`.
  - **RAG service:**
    - `retrieval.py`: shared snapshot checks and nearest-passage search;
    - `answering.py`: prompt version 1, the streaming OpenAI model and citation checking;
    - `POST /v1/answer` (server-sent events) and `GET /v1/passages/{id}`;
    - JSON logs.
  - **API:**
    - migration 0002 (trace ID, model, tokens, error on messages);
    - `POST /api/conversations`, `POST /api/conversations/{id}/messages` (streamed), `GET /api/passages/{id}`, `GET /api/analytics/interactions`;
    - `chat.py`: the relay and the recorder of every outcome;
    - JSON logs with the trace ID.
  - **Frontend:**
    - `Chat.tsx`: streamed answers, citation buttons, the source panel, Stop and New conversation;
    - `Insights.tsx`: Recharts stacked bars, tiles and a table view, loaded apart from the chat.
  - **Tests:** 99 in all, including the API's chat and analytics integration tests with a scripted RAG stream.
- **Decisions.** See the [decision log](./DECISION_LOG.md): the answer model, streaming and recording, trace IDs and logs, and the interaction chart.
- **Results.** See the Day 3 acceptance in the [roadmap](./ROADMAP.md). Each answer costs about $0.0002, and the logs hold no question or answer text.
- **Failures and recovery.**
  - **Chart:** the first version showed only hours with questions, and it refreshed before a stopped answer was recorded. The server now fills empty periods, and the chart reads again while an answer is in progress.
  - **Stop test:** the first Stop click came after the answer had finished, so it was repeated with a longer question.
- **Open items.**
  - **List questions:** "list all credit cards" retrieves too little (Day 4).
  - **Cross-language questions:** the plan in the Day 4 notes is unchanged.

## 2026-12-21 — Review of Days 1 and 2: four fixes, no blockers

- **Resume here.** Day 3, as in the entry below. Start from snapshot `87e0ee80…`, and show the chat only once a snapshot is ready.
- **Work completed.**
  - **Chunker version 4:** passages with no letters are dropped.
  - **Network pages:** branch and ATM pages get localized titles instead of their URLs.
  - **"Index again":** offered only for a verified copy, and after a failed send.
  - **API errors:** the API forwards the RAG service's stated 502 and 503 reasons.
  - **Tests:** 2 new.
- **Decisions.** See the [decision log](./DECISION_LOG.md): "Review of Days 1 and 2", plus updates to the chunking and frozen-export entries.
- **Results.**
  - **Checks:** the clean clone passes CI; no secrets are in the history; passage text is clean; packing round-trips.
  - **Re-index:** through the browser, 19,502 passages in 92 s. 15,608 vectors were reused, and 3,885 inputs were embedded because the network titles changed.
  - **Retrieval check:** unchanged, 3 of 4.
- **Failures and recovery.** None during the review.
- **Open items.**
  - **Search speed:** exact search scans about 120 MB of vectors per query (0.33–0.46 s per request). This is input for the Day 5 index decision.
  - **Language of links:** English and Russian service-network links open the Azerbaijani page.

## 2026-12-20 — Day 2 passed; the export is uploaded, stored in the browser, indexed and searchable

- **Resume here.** Start Day 3: chat end to end.
  1. Choose the generation model and record it. The account lists gpt-4.1, gpt-4o, gpt-5.x and gpt-6.x.
  2. Add `POST /v1/answer` in the RAG service. It retrieves from the conversation's pinned snapshot, streams the answer and validates the cited passage IDs. Then add the API's conversation and message tables and its streaming proxy.
  3. Start from the ready snapshot `87e0ee80…` (chunker version 4) that is already in the local database; no new upload is needed. `scripts/check_retrieval.py` shows what retrieval returns for each labeled question.
- **Work completed.**
  - **Contracts:** snapshot progress and errors; search request, hit and response.
  - **RAG service:**
    - `chunking.py`: structure-aware passages, one per service point;
    - `embeddings.py`: OpenAI embedder with token-per-minute pacing, and a hash embedder for tests;
    - `ingestion.py`: decoding with size caps, checksum reuse, background indexing with vector reuse, publish on success;
    - migration 0002: service points, embedding keys, constraint names;
    - `POST /v1/snapshots`, `GET /v1/snapshots/{id}`, `POST /v1/search`.
  - **API:** a gzip pass-through upload proxy; snapshot and search proxies that keep the RAG service's reasons.
  - **Frontend:**
    - `storage.ts`: gzip, 15-bit packing, checksum;
    - `Dataset.tsx`: upload, recovery, progress, re-index, remove;
    - `Search.tsx`.
  - **Scripts:** `scripts/check_retrieval.py`.
  - **Tests:** 79 in all, including the RAG service's integration tests for upload, reuse, failed-run recovery and search.
- **Decisions.** See the [decision log](./DECISION_LOG.md), entries dated 2026-12-20: browser storage; structure-aware passages; embedding reuse and pacing; the frozen export and the dense baseline.
- **Results.**
  - **Chrome:**
    - localStorage quota: 5.23 M characters;
    - browser copy: 2.35 M characters, recovered after reload with its checksum verified;
    - full index: 19,781 passages in 5 min 13 s, about $0.09;
    - re-indexes after chunker changes: 23 s and 41 s, reusing almost every vector.
  - **Final snapshot** (chunker version 3): 19,809 passages.
  - **Retrieval check:** 3 of 4 seed cases rank their evidence first.
  - **Checks:** `make check`, `make test`, `make frontend-check` and `make types` are clean.
- **Failures and recovery.**
  - **Rate limit:** the first index hit the 1 M tokens-per-minute limit at 6,605 passages and lost its vectors. Fixed with pacing and incremental writes; a test covers it.
  - **Slow query:** a single-statement vector reuse ran for minutes on unanalyzed rows. It was cancelled; the run was marked failed, as designed, and reuse was rewritten to work in batches.
  - **Oversized passages:** some table passages exceeded the size limit (long rows; PDF captions repeated in every group). Fixed in chunker versions 2 and 3.
- **Open items.**
  - **Cross-language retrieval:** the English question whose answer exists only in Azerbaijani is missed. Day 4, with hybrid search.
  - **Storage quotas:** Firefox and Safari were not measured.
  - **Old snapshots:** the local database holds 5 snapshots from testing (754 MB). They are kept, since pinned conversations will need old snapshots; cleanup is a Day 5 refresh concern.

## 2026-12-20 — Day 1 passed; scraper covers runtime data, PDFs, and branches and ATMs

- **Resume here.** Start Day 2.
  1. Freeze `data/exports/abb-2026-12-20.json` for evaluation (SHA-256 `7bd85c33…`; the full value is in the decision log). It comes from the third full crawl.
  2. Store the dataset in localStorage compressed. The export is 17.1 M characters; packed gzip is about 2.2 M. Measure the real quota in Chrome first.
  3. Build upload, chunking and embeddings. OpenAI access is confirmed: `scripts/check_openai.py` passes, and `text-embedding-3-small` returns 1,536 dimensions.
- **Work completed.**
  - **Day 1 stack:** services, database roles, contracts, frontend status page, Compose, CI.
  - **Scraper:**
    - CMS payload extraction with entry matching by `url` and by `slug`;
    - **runtime sources** (`runtime.py`, `widgets.py`): server actions and the JSON gateway, rendered where each page shows them;
    - **service points** (`service_points.py`): branches, departments, ATMs, payment terminals, offices abroad;
    - **documents** (`documents.py`, `archive.py`): PDFs extracted with pdfplumber, downloads cached; from the report pages, only the latest edition of each periodic report;
    - the census of components that yield no text.
  - **Export:** schema version 2.
  - **Tests:** 54 unit tests and 3 integration tests.
  - **Repository:** created and pushed to `github.com/refleks1a/abb_ta` (private).
- **Decisions.** See the [decision log](./DECISION_LOG.md), entries dated 2026-12-20: runtime data and service points; linked PDFs; the second full crawl; report pages (latest edition of each periodic report, chosen by the user).
- **Results.**
  - **Third full crawl:** 3,558 pages, 138 documents, 3,894 service points with coordinates; 182 runtime requests with no failures.
  - **Size:** 19.1 MiB, 4.2 MiB gzipped.
  - **Census:** two explained items.
  - **Day 1 acceptance:** passed.
- **Failures and recovery.**
  - The first full crawl missed 11 English and Russian entries (slug typos) and leaked HTML comments. Fixed.
  - The census exposed dropped HTML tables, untitled fee records and documents nested in tabs. Fixed and re-crawled.
  - The landing-page renderer recursed into itself. Fixed before any crawl.
- **Open items.**
  - The 18 scanned PDFs stay out: the user decided against OCR.
  - The localStorage strategy.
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
