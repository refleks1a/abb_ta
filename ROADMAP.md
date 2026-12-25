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
  - **Coverage:** 3,558 pages, 138 documents and 3,894 service point entries: 1,302 places, each once per language.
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

## Day 3b — Guardrails and the "Recent questions" table

Added after the Day 3 review. The guardrails come before Day 4, because Day 4 measures answer quality and starts sending earlier turns back to the model.

- **Hide answers without a source.** An answer with no valid citation is replaced by a fixed "not found" sentence in the reply's language. The model's original text is kept for review. Clarifying questions (Day 4) are their own reply type and are not checked.
- **Screen questions with OpenAI's moderation endpoint,** alongside embedding the question. A flagged question gets a polite refusal and the outcome "declined", and never reaches the chat model. If the moderation call fails, the question is answered and a warning is logged.
- **Remove card numbers and IBANs** (Luhn and mod-97 checked) before a question is stored or sent, and tell the user.
- **"Recent questions" table** under the chart: time, question, outcome, time to first words and answer, with outcome filters and paging. It is an operator's view of every question; Day 4b limits it to operators.
- Add an "Audience" note to the architecture: the brief names no audience, and the page serves one operator who uploads, chats and reviews usage.

- [x] **Acceptance check.** In Chrome: a flagged question is declined; a card number is removed with a note; an unsupported question shows the fixed sentence; the table lists, filters and pages questions and opens answers with their sources.
  - **Passed 2026-12-21.** A threat was declined with the English refusal, and the answer model was not called. A Luhn-valid card number was removed from the question shown, stored and sent to the RAG service, with a note, and the answer still cited its source. An off-topic question in Russian got the Russian fixed sentence; the model's own reply is stored beside it. The chart has a fifth series, "Declined". The table filters by outcome, shows an empty state, opens an answer with its source, and pages from 10 to 11 rows.

## Day 4 — Add hybrid retrieval, follow-ups, and card comparisons

- Run dense and lexical retrieval in parallel, fuse the rankings, and filter both branches by snapshot. Keep dense-only search available for the experiment.
- Resolve references from recent turns and ask for clarification when two products fit. Support two-card comparisons through the selectors and chat, retrieving evidence separately for each card.
- Answer location questions ("nearest branch or ATM", "open on Saturday", "cash-in ATM in Xırdalan") from the exported service points:
  - take the browser's geolocation or a named area resolved from the bank's own addresses and metro stations;
  - filter by kind and feature, then rank by distance;
  - cite the service-network page.
- Remove exact duplicate passages from the candidates, keeping the copy in the question's language. 2,045 of 19,502 passages (10.5%) repeat another passage's text; 1,242 of them are Azerbaijani text served again under English or Russian URLs.
- Expand the evaluation set toward 30 labeled cases, including Azerbaijani and English questions, similar names, missing facts, and ambiguous follow-ups. Reserve a subset for the final check. Include the two misses found in the Day 3 review: "ABB-nin SWIFT kodu nədir?" and "ABB-nin baş ofisi harada yerləşir?". Both are answered on the Rekvizitlər page, which dense search does not rank in its top 8.

- **Checkpoint 1, search quality: done 2026-12-22.** Hybrid search (keyword and dense ranks per language, fused, one copy per text, Azerbaijani versions of top hits), prompt version 2, `mode` on `/api/search`, the keep-alive fix and `safety_identifier`. The evaluation set has 31 cases; hybrid search finds the evidence for 22 of 22 dev cases, dense for 12. See the [decision log](./DECISION_LOG.md).
- **Checkpoint 2, conversation: done 2026-12-22.** The answer model gets the last three turns and four tools (search again, ask which product, list cards, compare cards), at most two per question; there is no rewrite step before every search. Comparisons stream as a table whose cells are each checked against their own card, and two card pickers start one. "Asked which product" is its own outcome in the chart and the table. `scripts/check_answers.py` checks the 22 dev cases and 21 conversations against the real model. A review the same day tested failure cases and load, and fixed 11 problems, two of them serious. See the [decision log](./DECISION_LOG.md).
  - **Passed in Chrome:** asked TamKart Gold's fee, compared it with Platinum without naming Gold, got "Hansı kartı nəzərdə tutursunuz?" for an ambiguous follow-up, and clicked an option to get the right commission. TamKart Max against Alpha Card shows the missing values as "Not found in the uploaded data".
- **Checkpoint 3, location: done 2026-12-22.** `find_service_points` answers by named area or shared location. The bank's own addresses place all 12 Baku districts, the regional towns tried and most metro stations, so no gazetteer was added. See the [decision log](./DECISION_LOG.md).

- [x] **Acceptance check.** Ask about one card, follow up without naming it, then compare two cards. Inspect evidence for both products and verify that a missing fee is displayed as unknown. Repeat an ambiguous follow-up and confirm that the app asks which card the user means. Ask for the nearest cash-in ATM to a named district and to a shared location, and check the distances.
  - **Passed 2026-12-22 in Chrome.** The card part passed with checkpoint 2: TamKart Gold's fee, a comparison without naming it, missing values shown as "Not found in the uploaded data", and "which card?" for an ambiguous follow-up.
  - **Named area:** "Xırdalanda cash-in bankomat haradadır?" lists five cash-in ATMs in Xırdalan, 0.3 to 1.3 km from its middle.
  - **Shared location:** tested with a made-up position in Nərimanov, not a real one. The five nearest cash-in ATMs are 290 to 940 m away, and SQL gives the same distances. Refusing to share is explained.

## Day 4b — Accounts with guest mode (Firebase)

Added after the Day 3 review. It comes after Day 4, because reopening a conversation needs follow-ups. It comes before Day 6, because the hosted app needs the operator role. It takes its time from the Day 7 buffer.

- **Guests** use the app without signing in. A random guest ID in the browser owns their conversations, and they see "my questions".
- **Sign-up** uses Google or email through Firebase Authentication. The guest's conversations move to the account, and the guest ID is replaced.
- **Signed-in users** can read their conversations on any device. Asking again needs the dataset in that browser, because the brief shows the chat only after processing; re-uploading the same export is instant.
- **Operators** are listed by account ID in `APP_OPERATOR_IDS`. Only they see every question, and only they can index a new export on the hosted app. Anyone can upload an export that is already indexed, and the page links to the current export.
- **Server checks:** the API verifies Firebase ID tokens and conversation ownership, and stores only the Firebase user ID. The Firebase code loads only when sign-in opens. Without Firebase settings, as in local runs, everything stays open.

- [x] **Acceptance check.** Ask as a guest, sign up, and read that conversation in a second browser. A non-operator can upload the current export and chat, but cannot index a different one or see other people's questions. An operator sees everyone's questions.
  - **Passed 2026-12-22 in Chrome and Safari.** A question asked as a guest moved to the account after a real Google sign-in, and could be read there while the browser held no dataset. As a normal account, the current export opened the chat and a different one was refused, leaving the working dataset in place. After its ID was added to `APP_OPERATOR_IDS`, the same account saw all 25 stored questions, those from before accounts included.
  - **Second browser:** the user signed in from Safari and confirmed that the app works there.

## Day 5 — Complete refresh and measure the retrieval choices

- Connect **Refresh from ABB** to the shared ingestion pipeline. Report progress, reuse an active job on repeat clicks, and reuse unchanged embeddings. Test success and interruption against an existing chat.
- Run dense-only and hybrid configurations (re-ranking was dropped on 2026-12-22, see the decision log) on the frozen snapshot using the Python runner and Langfuse. Hold the other settings fixed. Compare top-five evidence coverage, citation and answer accuracy, time to first answer text, and token use. Review at least one individual failure.
- Add OpenTelemetry spans for retrieval and generation, plus Prometheus metrics for errors, stage latency, and interrupted streams. Record the chosen retrieval default and its evidence in the decision log.

- [x] **Acceptance check.** A failed refresh leaves an earlier citation usable. A successful refresh is selectable for a new chat. A reviewer can reproduce the retrieval comparison from the recorded configuration and inspect a trace explaining one result.
  - **Passed 2026-12-22 in Chrome and Langfuse.** A refresh killed partway was reported as failed, and an earlier citation still opened. A complete one took 52 minutes and was one click away for new chats, while an earlier conversation kept its data. The comparison was run twice from recorded commits with the same outcome, and the traces of one question show why dense search misses it.

## Day 6 — Verify the reviewer experience

**Changed on 2026-12-22, with the user:** no public hosting. The demo runs from the user's Mac, and a reviewer runs the app with Docker Compose. Google Cloud asked for a card and a $50 hold, and the brief asks for a Docker image and a live demo, not for a website. See the decision log.

- Done: usage limits per address, per person and in total, off by default; scripts for a deployment to Cloud Run and Neon, kept in `deploy/` and never run on the real services.
- Done: a full content security policy.
- Done: the reserved evaluation cases, which showed that the earlier scores were too good, and a new set of 60 unseen questions: 83% fully right, 7% wrong.
- Check in a fresh browser that a reviewer can upload, chat, compare cards, inspect sources, and view charts.

- [x] **Acceptance check.** From a fresh browser session on a clean Compose start, complete a cited conversation, a comparison and a location question, and see them in the chart.
  - **Passed 2026-12-22.** A fresh copy following the README was up in 72 s and had indexed the export in 5.5 minutes. The questions of [DEMO.md](./DEMO.md) all behaved as described.

## Day 7 — Rehearse, fix blockers, and prepare the handoff

- Finish the README with setup, environment variables, scrape and upload commands, deployment details, evaluation commands, results, and known limitations. Verify startup from a clean checkout.
- Rehearse a short walkthrough: upload a snapshot, ask an Azerbaijani follow-up, compare two cards, inspect a citation, and show the interaction chart. Then sign up and read the guest conversation from the account. Prepare one experiment that explains a design choice and one failure that shows the system’s limits.
- Check the final revision against the Word brief, run CI, and prepare the code and demo instructions for the HR submission.

- Done 2026-12-24: the revision was checked against the brief line by line, and what the check found was fixed (see the decision log). The rehearsal and the hand-in remain.

- [ ] **Acceptance check.** A reviewer can run the submitted revision using the README, reproduce the documented experiment, and follow the demo without manual database edits.

## If time gets tight

Protect the assignment workflow first: scraping, browser upload and persistence, grounded chat through the two services, stored history, charts, Docker, and documentation. Use the Day 3 demo as the regression check. Time-box dashboard polish before cutting into deployment verification or rehearsal. Record any deferred work and the evidence behind that choice in the decision log.
