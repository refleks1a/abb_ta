# ABB AI Engineer case study — architecture decisions

This record describes the system as built; it began as the design and was updated as measurements changed it. The one-week assignment ends with a code submission to HR, a live demo, and a code walkthrough. The source of the requirements is [ABB’s case study](./ABB_DS_SW_CASE_STUDY.docx).

## Assignment scope

Scrape textual content from ABB’s official website. Let users upload the extracted dataset and save it in browser `localStorage`. Once processing succeeds, provide a chat grounded in that dataset using an OpenAI model. Use JSON between microservices, persist questions, answers, and timestamps, visualize interactions with a charting library, and package the application with Docker. ABB evaluates functionality, code quality, resource use and response time, UI design, and documentation.

Our additions are verifiable source passages, two-card comparisons, a one-click refresh, streamed answers, and a reproducible retrieval evaluation.

**Audience.** The brief names no audience. Its flow (upload the extracted data, then chat, then chart the stored interactions) describes one person who loads the bank's data, asks questions and reviews usage. The page therefore serves that operator: the chart and the "Recent questions" table show every stored interaction. With accounts switched on, guests and signed-in customers see their own conversations, and only operators see everyone's questions and the analytics.

## System boundaries

One repository contains a Python scraper, two typed async FastAPI services, and a React/TypeScript frontend. Docker Compose runs the application locally.

| Component | Responsibility |
|---|---|
| Scraper | Crawl ABB with bounded concurrency using HTTPX and Beautiful Soup. Export structured JSON suitable for upload or automated ingestion. |
| Frontend | Handle file upload and local storage, show indexing progress, stream chat, display source passages and comparison tables, and chart interaction data with Recharts. |
| Application API | Own conversations, snapshot selection, messages, timestamps, completion status, and analytics. Coordinate ingestion and forward streamed responses to the browser. |
| RAG service | Own source snapshots, passage creation, embeddings, indexing, retrieval, and grounded generation. Call OpenAI through its SDK. |
| PostgreSQL | Use separate schemas for application and RAG data, each owned by its service's own database role so neither service can read the other's tables. Store passages, embeddings, and lexical indexes together with pgvector and PostgreSQL full-text search. |

The application API calls the RAG service over HTTP with JSON requests. Streaming endpoints carry incremental events. The browser communicates with the application API. Keep the OpenAI key server-side.

## Upload, refresh, and snapshot identity

- **Upload dataset** saves the extracted file in browser local storage and submits it for indexing. The file is gzipped and packed 15 bits per character: the 19.1 MiB export takes 2.35 M of Chrome's 5.2 M characters. On reload the page restores the file and verifies its checksum. The same gzip bytes are uploaded with `Content-Encoding: gzip`. A quota failure stops the upload with a message.
- **Refresh from ABB** starts a background scrape and feeds its output into the same indexing pipeline. A worker in its own container asks the RAG service for work and hands back the export. One job runs at a time: a repeat click returns the active one. The page shows its progress, and a job whose worker is silent for two minutes has failed. An export with less than 80% of the current pages, or of the branches, ATMs or payment terminals, is refused. Reuse embeddings when their input and embedding configuration are identical.
- **Publish on success.** Build a new snapshot before making it the default for new chats. A failed refresh leaves the last ready snapshot available.
- **Pin each conversation to a snapshot.** The API resolves the dataset ID from the conversation and passes it to every retrieval branch. Show the collection date in the UI. A Friday refresh can change the answer in a new chat while a Monday chat still cites Monday’s saved passage.

## Accounts

Accounts are optional and off without a Firebase project in the settings; then everything is open.

- **Identity.** A signed-in browser sends its Firebase ID token with each request. The API checks the signature against Google's public keys, and the project, issuer and lifetime. A guest's browser sends a random ID it made up, which works like a password for that guest's conversations. A token that is not valid is refused, never read as a guest.
- **Ownership.** Each conversation stores its owner: the account ID, or a hash of the guest ID. Only the owner lists, reads or continues it, not even an operator; to anyone else it does not exist (404). No email or name is stored.
- **Handover.** Signing in moves the guest's conversations to the account in one transaction and retires the guest ID, which then owns nothing and can start nothing.
- **Operators.** Listed by account ID in `APP_OPERATOR_IDS`. They read every question through the analytics endpoints, and only they can index a new export. Anyone else's upload is accepted only if the same file is already indexed; the RAG service checks this before it parses or embeds anything.
- **Page weight.** Firebase is a separate 35 kB download, fetched when sign-in opens or in a browser that is signed in.

## Ingestion and provenance

Preserve headings, paragraphs, lists, FAQ pairs, and table structure in the export. Retain source snapshots for completeness and omit repeated navigation and boilerplate from searchable text.

ABB's pages are rendered by Next.js from a headless CMS, and tariff tabs and FAQ answers exist only in the React Server Components payload. The scraper therefore reads the page entry's CMS `sections` and maps each component to an export block (headings, paragraphs, lists, label/value terms, tables, FAQ pairs), keeping the component and CMS ID for tracing. It falls back to visible text when no entry is found. Language versions differ in content, so every page and passage keeps its language.

Some content is never in a page's payload: the browser loads it at runtime from Next.js server actions and the site's JSON gateway. This covers:
- branch, department, ATM, payment-terminal and abroad-office lists;
- cashback categories and Faydalı Club partners;
- FaydaMax tiers and FAQ;
- calculator rates, currency rates and awards.

The scraper fetches these sources in each language and renders them where the page's placeholder component sits. Branches, ATMs and terminals are also exported as structured **service points** with coordinates, opening hours, metro stations and the site's own filter labels, so that "nearest" questions can be answered by distance. A census of components that yielded no text shows any runtime content still missing.

Linked PDFs (tariffs, requisites, research) become pages of their own, with tables kept as rows and columns. The report pages (reports, documents, investor relations, procurement reports) also keep periodic series: about 550 disclosures since 2016, plus every past version of the standard terms. From these, only the latest edition of each report type is extracted, along with every undated document such as tariffs, forms and policies. That covers the current quarter's statements and risk reports, the latest IFRS statements, the sustainability report and the current standard terms. Older editions are recorded and reported as skipped.

- Split prose at heading and paragraph boundaries: up to 1,500 characters (about 500 tokens), with 150 characters of overlap when splitting a long section. A section under 450 characters absorbs its subsections.
- Keep an FAQ question with its answer. Split long tariff tables and terms by row groups, repeating the caption and column headers. A context line over 300 characters is kept whole once and repeated only in short form.
- Make one passage per service point, so a branch or ATM can also be found by name or address. The service-network pages load their lists at runtime and have no export entry, so they get localized titles ("Bankomatlar", "Branches").
- Drop a passage with no letters at all, such as a chart label or page number from a PDF.
- Embed the page title, heading path and passage text. Keep the source passage separately so **View source** can show the saved wording, page title, collection date, and live URL.
- Reuse a vector when its input, model and dimensions match an earlier passage (`embedding_key`). Write vectors as they arrive so a failed run keeps them, and pace requests to the account's tokens-per-minute limit.

| Record | Fields needed for retrieval, reproducibility, or display |
|---|---|
| Snapshot and ingestion run | Dataset ID, checksum, status, parser and chunker versions, embedding model and dimensions |
| Page | Page and dataset IDs, canonical URL, title, language, collection time, content hash, structured source blocks |
| Passage | Passage and source IDs, block position, heading path, product ID (reserved, not filled: cards are found by their page address), passage type, display text, embedding input, vector, lexical terms |
| Service point | Point and dataset IDs, kind (branch, department, ATM, payment terminal, office abroad), language, name, address, coordinates, hours, phones, metro stations, features, source URL |
| Conversation and message | Conversation and dataset IDs, original question, resolved query (the last search made), answer, reply type (answer, clarification, comparison, places or location request) with its options or table, cited passage IDs, timestamps, interaction type, completion status, timings and tool steps |

## Retrieval and generation

1. **Resolve conversation context.** The API sends the last three turns that got a reply, never a declined one. The answer model decides what it needs: it answers from the passages when they suffice, searches again with its own query, lists or compares cards, or asks which product the user means when two fit. It may use at most two tools per question. The "which one?" sentence is fixed text, its options must be products named in the conversation, the question, the sources or the card list, and it is never asked twice in a row. There is no rewrite step before every search; measured, it added 1.2–1.6 s to every question (see the decision log). Use history to resolve the subject and the uploaded corpus to establish product facts.
2. **Select the retrieval plan.** A first question triggers one search. A follow-up triggers two, merged: the question alone (eight passages), and the question joined to the earlier ones (four more). A comparison of two to five cards gathers evidence for each card separately: its summary and tariff tables in the question's language and in Azerbaijani (English, for an Azerbaijani question), and its page's closest passages to the requested attributes. A list of cards takes the summary table of every card page, and the tariffs when asked for. The card selectors and conversational comparisons use the same plan.
3. **Run hybrid search.** OpenAI `text-embedding-3-small` at 1,536 dimensions with exact cosine search in pgvector, and PostgreSQL full-text search (`simple` configuration, GIN index). The keyword index weights what a passage is about (page title, headings, a table's row labels, an FAQ entry's question) above its text. Both sides are compared without Azerbaijani's own letters, so "voen" finds "VÖEN". Query words lose common Azerbaijani, Russian and English endings and match as prefixes; each is weighted by its rarity, and adjacent words also count as a phrase. Both branches filter by snapshot and rank within each language: Azerbaijani, English and Russian.
4. **Fuse.** 40 candidates per branch and language are merged by reciprocal rank fusion, the question's language weighted 1.0 and the others 0.5. Copies of one text are reduced to the copy in the question's language. The Azerbaijani version of the top two English or Russian hits joins them, because the Azerbaijani pages are the most complete. The three best keyword matches in the question's language always have a place among them, because a two-word lookup says too little for dense search. The top eight go to generation. Preserve evidence for both cards in a comparison.
5. **Answer location questions from service points.** The answer model only recognises the question and calls `find_service_points` with the kind, the features and the area. Code does the rest and writes the reply:
   - **The position:** a named area, or the browser's geolocation when the user shares it. An area is matched against the bank's own addresses, names and metro stations in all three languages. A district, town or settlement comes before a station, a landmark or a street of the same name, and its position is the median of the points there. Without a known place the app asks for one.
   - **The query:** filter by kind and feature (cash-in, weekends, 24/7, safe box), then rank by great-circle distance, places inside the area first. Machines at one spot are one result. Features come from the Azerbaijani copy, the only one that has every label, and weekend hours count even without the label. Where the language versions give different hours, the Azerbaijani ones are shown with a note.
   - **Privacy:** no external geocoder. A shared position is used for one question, and never stored, logged or sent to OpenAI. The list it produces is shown but not stored, because the five nearest ATMs would show where the user was.
6. **Generate and cite.** Assign source IDs to retrieved passages and validate cited IDs against that set. Evaluate separately whether each source supports the claim. A comparison is written as JSON held to a schema with one field per card. A cell counts only when it cites a source of its own card and is the kind of value its row asks for (a price has an amount); any other cell shows “Not found in the uploaded data”. The reply's language is worked out from the question without its card names, and stated to the model. Preserve distinctions such as domestic versus foreign ATM fees.

**Guardrails.** Three checks keep answers inside the uploaded data and keep sensitive numbers out of it:

- **Card numbers and IBANs.** The API removes numbers that pass the Luhn or mod-97 check before the question is stored or sent to the RAG service. The opening `message` event carries the question as stored, so the page shows what was kept.
- **Moderation.** The RAG service sends the question to OpenAI's free `omni-moderation-latest` while it embeds and searches it. A flagged question ends with a fixed refusal and the outcome "declined"; the answer model never sees it. If the check fails, the question is answered and a warning is logged.
- **No source, no answer.** An answer with no valid citation is replaced by a fixed sentence in the reply's language. The `done` event carries the replacement, and the API stores both the shown text and the model's own.

This combines a bounded tool loop, separate evidence per card for comparisons, and hybrid retrieval in a Python workflow. Open-ended agent planning and graph retrieval are outside the initial design because the data source and supported retrieval paths are already known.

**Why pgvector?** The workload needs snapshot and product filters, lexical search, vector search, and citation lookup over the same passages. PostgreSQL supports these in one store. FAISS would require coordinating index files and passage metadata. Chroma supports filtered retrieval but would add a second store. Measure corpus size and deployed retrieval latency before considering an HNSW index or a dedicated vector service.

## Streaming and analytics

Stream OpenAI text deltas through both services to the browser using server-sent events consumed with `fetch`. Show searching, writing, and complete states. Render recognized citations as their markers complete and comparison rows when their cells and references are available. Mark interrupted streams explicitly. Measure time to first **answer text** separately from time to the first status event.

Events come in a fixed order: `message`, `status: searching`, `sources`, `status: writing`, `delta`…, then `done` or `error`. Each tool adds a `status` naming the step and an updated `sources`; a `status` other than `writing` discards text streamed before it. A comparison sends `comparison` (its columns) and one `row` per attribute instead of text; a location reply sends one `places` event. The API stores each question as `streaming` before calling the RAG service, then records it once as completed, failed or interrupted, with the partial answer, checked citations, timings, tokens, model and trace ID.

Store interaction history in PostgreSQL. Chart questions over time and the frequency of answers with missing information. List the questions themselves, newest first, with their answers and outcomes, paged by a cursor on (time, ID). Distinguish incomplete turns from completed answers in analytics. The analytics endpoint returns every hour or day of the window, cut in the viewer's time zone.

## Observability and experiments

| Tool | Purpose |
|---|---|
| Python logging | Emit structured JSON events to stdout with severity, service, stage, job or trace ID, duration, and error type. Keep raw user conversations out of operational logs. |
| OpenTelemetry | Propagate trace context across both services. Trace moderation, embedding, dense and keyword search, each model call and tool, and ingestion. Spans hold names, counts, times and passage IDs, never text or positions. Sent to any OTLP receiver when one is configured. |
| Prometheus | Track request and error counts, stage latency, time to first answer text, total latency, indexing failures, and interrupted streams. Use low-cardinality labels. Served on a port of its own that is not published. |
| Langfuse, Git, and a Python evaluation runner | Version labeled cases in Git, run reproducible experiments, and inspect per-case traces and scores in Langfuse. Use curated cases for full-content traces. |

There are 31 hand-labeled cases, 34 conversations and 120 questions generated from random passages, all against a frozen ABB snapshot. They include Azerbaijani and English questions, inflection variants, similar product names, ambiguous follow-ups, missing information, and comparisons. Evidence is labeled by source page, section, and quotation, so chunking experiments can reuse the labels. 9 hand-labeled and 60 generated cases were kept back for the final check.

**Dense only** and **hybrid** search, and the answer models, were compared with the same corpus, chunks, prompt, and questions. Tracked were evidence in the top five, coverage of both products, correct reference resolution or clarification, factual and citation accuracy, appropriate abstention, token use, and latency. Each run records the Git commit, snapshot checksum, model and prompt versions, and retrieval configuration in `eval/results/`.

## Deployment and open decisions

The app is delivered as Docker images that one `docker compose up` starts. It is not hosted publicly (decided on 2026-12-22). The code is ready for it: usage limits, retirement of old snapshots, identity tokens between the services, and a refresh that runs as a job; [deploy/](./deploy/README.md) has scripts for Google Cloud Run with PostgreSQL on Neon, which have not been run on the real services. There the React build is served by the public application service, and the RAG service stays private.

| Decision still open | Evidence needed |
|---|---|
| Chunk size, overlap, and candidate counts | Compare retrieval coverage and answer quality on labeled passages, especially tariff tables. |
| Azerbaijani lexical analysis | Inspect missed matches for inflections, aliases, and spelling variants before changing analyzers. |
| Vector index type | Measure deployed retrieval latency at the actual corpus size. |

**Settled on Day 5:** hybrid search over dense (64 to 66 of 66 answers correct against 48 to 50), no re-ranker, and `gpt-6-luna` as the answer model, as models at 7 to 20 times its price got no more right. See the [decision log](./DECISION_LOG.md).

Update this record when measurements change a decision. Keep the experiment run or trace that motivated the change.
