# Retrieval evaluation cases

Hand-labeled questions with the evidence that answers them. Labels name the source page,
section path, row label and a verbatim quotation, not passage IDs, so they still apply
after chunking changes. There are 31 cases: 22 for tuning (`dev`) and 9 reserved for the final check (`holdout`).

Each line of `cases/*.jsonl` is one case:

| Field | Meaning |
|---|---|
| `id` | Stable, readable identifier |
| `split` | `dev` for tuning; `holdout` was kept back for the final check on Day 6 |
| `language` | Language of the question: `az`, `en` or `ru` |
| `question` | Asked exactly as written |
| `previous` | For a follow-up: the earlier questions of the conversation, oldest first |
| `expected` | Facts a correct answer must state, including units and conditions |
| `evidence` | Every source that answers it, any one of which counts: `url`, `section` path, `label`, `quote`, and the CMS component and IDs when known |
| `tags` | Categories for slicing results (fee, qualifier, cross-language, comparison, missing, …) |
| `notes` | What makes the case hard, or what a wrong answer would look like |

The seed cases (`seed.jsonl`) come from pages inspected on 2026-12-20; `day4.jsonl` adds 25 from the snapshot in use on 2026-12-22, with every quote checked against its passages.

## Frozen export

Cases are checked against the third full crawl, in the repository as
`data/abb-2026-12-20.json.gz`. Unpacked, its SHA-256 is
`7bd85c339f86cb7a109b8496232bd373b42f212e9a6e2d1a2f6887d3c1f98ff1`. Every evidence quote
was confirmed present in it on 2026-12-20. Verify a copy with
`gunzip -c data/abb-2026-12-20.json.gz | shasum -a 256`.

`scripts/check_retrieval.py` asks each question through the running API and reports the rank
of its evidence among every passage the answer model would see. A follow-up is asked alone
and joined to its previous questions; the joined result counts. It checks the `dev` split
unless told otherwise:

```bash
uv run python scripts/check_retrieval.py                 # hybrid search, dev cases
uv run python scripts/check_retrieval.py --mode dense    # the dense baseline
```

On 2026-12-22, hybrid search found the evidence for 22 of 22 dev cases and dense search for
13 (see the [decision log](../DECISION_LOG.md)). After a refresh the scripts still use the
snapshot of this export, found by its checksum. Tune on `dev` only. The `holdout` split
was run once tuning was done; as its failures were then read, it is no longer unseen.

## Comparisons

`scripts/compare.py` answers every dev case with each option, side by side on the frozen
snapshot, and has a judge model grade the answers against the `expected` facts:

```bash
uv run --env-file .env python scripts/compare.py retrieval           # dense or hybrid search
uv run --env-file .env python scripts/compare.py models --runs 2     # answer models
```

Each takes under a minute and writes `results/<date>-<experiment>.json`: the commit, the
snapshot's checksum, the models, the prompt version and search settings, a summary, and every
answer with its grade and the judge's reason. What came out is in the
[decision log](../DECISION_LOG.md).

With `LANGFUSE_*` keys in `.env`, a run also appears in [Langfuse](https://langfuse.com): the
cases as the dataset `abb-dev-cases`, an experiment per option and repeat, and for every answer
a trace with its steps, the sources the model saw, and its scores. The time of a trace as a
whole includes waiting for a free slot; the step `answer` is the time of the answer itself. Both
comparisons use about 6,000 of the free plan's 50,000 units a month.

## Questions from random passages

`generated/dev.jsonl` and `generated/holdout.jsonl` hold 60 questions each, written by
`scripts/make_cases.py` from passages picked by chance. **Do not read the holdout file or its
failures;** once read, it is a tuning set. The script therefore prints only its scores:

```bash
uv run --env-file .env python scripts/compare.py unseen --runs 3
uv run --env-file .env python scripts/compare.py final --runs 5      # the 9 reserved cases
```

On 2026-12-22: 83% of 180 answers had every expected fact, 7% were wrong, and the rest were
incomplete, gave two values, or did not find it. The 9 reserved cases, run just before, gave 21
right answers of 45 ([record](./results/2026-12-22-final.json)); the
[decision log](../DECISION_LOG.md) explains the difference.

## Conversations

`conversations.jsonl` holds 34 conversations that check what kind of reply each turn gets.
Turns are asked in order, and each sees the real replies before it.

| Field of a turn | Meaning |
|---|---|
| `question` | Asked as written; `pick` instead clicks the offered option that holds this text |
| `compare` | Card IDs, as the card pickers send them |
| `reply` | The kind of reply allowed: `answer`, `clarification`, `comparison`, `places` or `location_request`, or a list of them |
| `location` | A position the user shares; made up, near Nərimanov |
| `places` | How near the first place is, a word of its address, and a feature all of them have |
| `contains`, `excludes` | Facts the reply must, or must not, state |
| `options`, `cards`, `tool`, `guardrail` | Options offered, cards compared, a tool used, the guardrail that fired |

`scripts/check_answers.py` runs these and the dev cases against the real answer model. It
also checks the reply's language, and that each dev answer cites a passage holding its
evidence. It calls the RAG service's code directly, so no test question is stored. A run is
78 replies, takes about 25 seconds and costs about $0.02:

```bash
uv run --env-file .env python scripts/check_answers.py            # once
uv run --env-file .env python scripts/check_answers.py --runs 4   # to see how stable it is
```

The model does not reply the same way every time, so judge a change by several runs. The
conversations were tuned on; the generated `holdout` questions are the unseen test.
