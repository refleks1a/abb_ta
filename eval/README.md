# Retrieval evaluation cases

Hand-labeled questions with the evidence that answers them. Labels name the source page,
section path, row label and a verbatim quotation, not passage IDs, so they still apply
after chunking changes. The goal is about 30 cases by Day 4 (see [ROADMAP](../ROADMAP.md)).

Each line of `cases/*.jsonl` is one case:

| Field | Meaning |
|---|---|
| `id` | Stable, readable identifier |
| `split` | `dev` for tuning; `holdout` is run only for the final check (Day 6) |
| `language` | Language of the question: `az`, `en` or `ru` |
| `question` | Asked exactly as written |
| `expected` | Facts a correct answer must state, including units and conditions |
| `evidence` | Supporting sources: `url`, `section` path, `label`, `quote`, and the CMS component and IDs when known |
| `tags` | Categories for slicing results (fee, qualifier, cross-language, comparison, missing, …) |
| `notes` | What makes the case hard, or what a wrong answer would look like |

The seed cases come from pages inspected on 2026-12-20.

## Frozen export

Cases are checked against `data/exports/abb-2026-12-20.json` (third full crawl, not
committed), SHA-256
`7bd85c339f86cb7a109b8496232bd373b42f212e9a6e2d1a2f6887d3c1f98ff1`. Every evidence quote
was confirmed present in it on 2026-12-20. Verify a copy with
`shasum -a 256 data/exports/abb-2026-12-20.json`.

`scripts/check_retrieval.py` asks each question through the running API and reports the rank
of its evidence. On the dense baseline, 3 of 4 seed cases rank their evidence first; the
cross-language case is missed (see the [decision log](../DECISION_LOG.md)).
