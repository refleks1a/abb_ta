# ABB case study roadmap

Use Day 1 through Day 7 relative to the start of implementation. Tick a milestone after its acceptance check passes. The [assignment](./ABB_DS_SW_CASE_STUDY.docx) defines the deliverables, the [architecture](./ARCHITECTURE.md) describes the design, and the [decision log](./DECISION_LOG.md) records what we learn.

The first working demo is due on Day 3: a reviewer uploads a real ABB export, asks a question, opens its source, and sees the interaction in a chart. The rest of the week builds on that path.

## Day 1 — Inspect the source and establish the development environment

- Inspect ABB’s site structure, language variants, product pages, FAQs, and tariffs. Identify text that requires special handling, such as linked documents or dynamically rendered tables. Define how the scraper will report discovered, extracted, skipped, and failed URLs.
- Export representative pages for two cards. Preserve headings, table headers, units, footnotes, canonical URLs, and collection dates. Hand-label a few questions and supporting excerpts before building retrieval.
- Bring up the two FastAPI services, React app, and PostgreSQL with pgvector under Docker Compose. Establish migrations, service health checks, typed JSON contracts, and CI checks. Confirm access to the required OpenAI models and identify any cloud setup dependencies early.

- [x] **Acceptance check.** Start the stack from the documented commands, pass a request between services, and trace one tariff value in the sample export back to its row, column, and qualifier. *(Passed 2026-12-20: `make up` from a clean volume; API → RAG → database; TamKart Classic → Tariflər → Komissiya traced in `abb-2026-12-20.json` to CMS term #11861 with both conditions. See the [session log](./SESSION_LOG.md).)*

## Day 2 — Build upload, ingestion, and the first searchable snapshot

- Run the scraper across the agreed scope and inspect the crawl report. Measure the real export against browser local storage. Try lossless compression if needed and make a quota failure visible to the user.
- Implement upload, local persistence, processing status, structure-aware chunking, and batched embeddings. Store source passages and vectors together. Publish a snapshot after indexing succeeds.
- Freeze an export for evaluation and record its checksum. Use exact cosine search as the first retrieval baseline.

- [x] **Acceptance check.** Reload the browser and recover the uploaded dataset. Retrieve a labeled passage from the ready snapshot by question. Record actual coverage, export size, passage count, and any unresolved storage limitation.
  - **Passed 2026-12-20 in Chrome.** The dataset was recovered after a reload with its checksum verified and indexed from the stored copy. "TamKart Classic kredit kartında komissiya nə qədərdir?" returns the labeled tariff row at rank 1.
  - **Coverage:** 3,558 pages, 138 documents and 3,894 service points.
  - **Size:** the export is 19.1 MiB; the browser copy is 2.35 M of 5.23 M characters.
  - **Passages:** 19,809 at acceptance; 19,502 after the 2026-12-21 review dropped letterless PDF fragments.
  - **Storage limitation:** the quota was measured in Chrome only.

## Day 3 — Deliver the first end-to-end demo

- Pin a conversation to a ready snapshot. Send a question from React through both services to OpenAI and stream the answer back. Make each citation open its saved passage, title, collection date, and live URL.
- Persist the question, answer, timestamp, and completion state. Populate the interaction chart from PostgreSQL. Add structured logs and propagate a trace ID across both services.
- Exercise a supported question, an unsupported question, and a stream interrupted by the client.

- [x] **Acceptance check.** From the browser, complete the upload-to-chart demo. Verify a fee against its saved source and confirm an interrupted answer is recorded separately from a completed one.
  - **Passed 2026-12-21 in Chrome**, on snapshot `87e0ee80…` with `gpt-6-luna`.
  - **Fee:** "TamKart Classic kredit kartında komissiya nə qədərdir?" gets both sides of the fee: credit 2.5% (min. 2 AZN); debit free up to 3,000 AZN a month, 1% above (min. 1 AZN). Its citation opens the saved Tariflər passage, which states the same values.
  - **Unsupported:** a question about ABB's share price gets "the uploaded ABB data does not contain…" with no citation, and is counted as not found.
  - **Stopped:** two answers stopped with Stop are stored as interrupted, apart from completed ones, and the chart shows them as "Stopped by the user".
  - **Chart:** 5 questions in the last 24 hours: 2 answered with a source, 1 not found, 2 stopped.
  - **Cost and speed:** about $0.0002 per answer. First words arrive 1.9–4.9 s after asking; the slowest includes a cold first search of 2.9 s.
  - **Weak answer, for Day 4:** "list all ABB credit cards with their limits, rates and fees", asked in Russian, finds only one card. A list question needs more than eight passages.

## Day 4 — Add hybrid retrieval, follow-ups, and card comparisons

- Run dense and lexical retrieval in parallel, fuse the rankings, and filter both branches by snapshot. Keep dense-only search available for the experiment.
- Resolve references from recent turns and ask for clarification when two products fit. Support two-card comparisons through the selectors and chat, retrieving evidence separately for each card.
- Answer location questions ("nearest branch or ATM", "open on Saturday", "cash-in ATM in Xırdalan") from the exported service points:
  - take the browser's geolocation or a named area resolved from the bank's own addresses and metro stations;
  - filter by kind and feature, then rank by distance;
  - cite the service-network page.
- Remove exact duplicate passages from the candidates, keeping the copy in the question's language. 2,045 of 19,502 passages (10.5%) repeat another passage's text; 1,242 of them are Azerbaijani text served again under English or Russian URLs.
- Expand the evaluation set toward 30 labeled cases, including Azerbaijani and English questions, similar names, missing facts, and ambiguous follow-ups. Reserve a subset for the final check. Include the two misses found in the Day 3 review: "ABB-nin SWIFT kodu nədir?" and "ABB-nin baş ofisi harada yerləşir?". Both are answered on the Rekvizitlər page, which dense search does not rank in its top 8.

- [ ] **Acceptance check.** Ask about one card, follow up without naming it, then compare two cards. Inspect evidence for both products and verify that a missing fee is displayed as unknown. Repeat an ambiguous follow-up and confirm that the app asks which card the user means. Ask for the nearest cash-in ATM to a named district and to a shared location, and check the distances.

## Day 5 — Complete refresh and measure the retrieval choices

- Connect **Refresh from ABB** to the shared ingestion pipeline. Report progress, reuse an active job on repeat clicks, and reuse unchanged embeddings. Test success and interruption against an existing chat.
- Run dense-only, hybrid, and hybrid-plus-reranking configurations on the frozen snapshot using the Python runner and Langfuse. Hold the other settings fixed. Compare top-five evidence coverage, citation and answer accuracy, time to first answer text, and token use. Review at least one individual failure.
- Add OpenTelemetry spans for retrieval and generation, plus Prometheus metrics for errors, stage latency, and interrupted streams. Record the chosen retrieval default and its evidence in the decision log.

- [ ] **Acceptance check.** A failed refresh leaves an earlier citation usable. A successful refresh is selectable for a new chat. A reviewer can reproduce the retrieval comparison from the recorded configuration and inspect a trace explaining one result.

## Day 6 — Deploy and verify the reviewer experience

- Deploy the public application and private RAG service to Cloud Run, provision Cloud SQL with pgvector, and run refresh as a Cloud Run Job. Protect ingestion actions, set demo usage limits, and preload a real snapshot.
- Test streaming through the hosted URL. Inspect logs and metrics for a completed request and a failed job. Check that a reviewer can open chat, compare cards, inspect sources, and view charts.
- Run the reserved evaluation cases against the chosen configuration. Record observed limitations and deployed retrieval latency.

- [ ] **Acceptance check.** From a fresh browser session, complete a cited conversation on the hosted app and find its trace. Repeat the core demo locally with Compose so both delivery paths are verified.

## Day 7 — Rehearse, fix blockers, and prepare the handoff

- Finish the README with setup, environment variables, scrape and upload commands, deployment details, evaluation commands, results, and known limitations. Verify startup from a clean checkout.
- Rehearse a short walkthrough: upload a snapshot, ask an Azerbaijani follow-up, compare two cards, inspect a citation, and show the interaction chart. Prepare one experiment that explains a design choice and one failure that shows the system’s limits.
- Check the final revision against the Word brief, run CI, verify the hosted link, and prepare the code and demo instructions for the HR submission.

- [ ] **Acceptance check.** A reviewer can run the submitted revision using the README, reproduce the documented experiment, and follow the demo without manual database edits.

## If time gets tight

Protect the assignment workflow first: scraping, browser upload and persistence, grounded chat through the two services, stored history, charts, Docker, and documentation. Use the Day 3 demo as the regression check. Time-box reranker tuning and dashboard polish before cutting into deployment verification or rehearsal. Record any deferred work and the evidence behind that choice in the decision log.
