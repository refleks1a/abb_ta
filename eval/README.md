# Retrieval evaluation cases

Hand-labeled questions with the evidence that answers them. Labels name the source page,
section path, row label and a verbatim quotation, not passage IDs, so they still apply
after chunking changes. There are 31 cases: 22 for tuning (`dev`) and 9 reserved for the final check (`holdout`).

Each line of `cases/*.jsonl` is one case:

| Field | Meaning |
|---|---|
| `id` | Stable, readable identifier |
| `split` | `dev` for tuning; `holdout` is run only for the final check (Day 6) |
| `language` | Language of the question: `az`, `en` or `ru` |
| `question` | Asked exactly as written |
| `previous` | For a follow-up: the earlier questions of the conversation, oldest first |
| `expected` | Facts a correct answer must state, including units and conditions |
| `evidence` | Every source that answers it, any one of which counts: `url`, `section` path, `label`, `quote`, and the CMS component and IDs when known |
| `tags` | Categories for slicing results (fee, qualifier, cross-language, comparison, missing, …) |
| `notes` | What makes the case hard, or what a wrong answer would look like |

The seed cases (`seed.jsonl`) come from pages inspected on 2026-12-20; `day4.jsonl` adds 25 from the snapshot in use on 2026-12-22, with every quote checked against its passages.

## Frozen export

Cases are checked against `data/exports/abb-2026-12-20.json` (third full crawl, not
committed), SHA-256
`7bd85c339f86cb7a109b8496232bd373b42f212e9a6e2d1a2f6887d3c1f98ff1`. Every evidence quote
was confirmed present in it on 2026-12-20. Verify a copy with
`shasum -a 256 data/exports/abb-2026-12-20.json`.

`scripts/check_retrieval.py` asks each question through the running API and reports the rank
of its evidence among every passage the answer model would see. A follow-up is asked alone
and joined to its previous questions; the joined result counts. It checks the `dev` split
unless told otherwise:

```bash
uv run python scripts/check_retrieval.py                 # hybrid search, dev cases
uv run python scripts/check_retrieval.py --mode dense    # the dense baseline
```

On 2026-12-22, hybrid search found the evidence for 22 of 22 dev cases and dense search for
12 (see the [decision log](../DECISION_LOG.md)). Tune on `dev` only; the `holdout` split is
for the final check on Day 6.
