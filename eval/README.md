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

The seed cases come from pages inspected on 2026-12-20. Check the quotes again against the
frozen snapshot once one exists (Day 2).
