import type { ComparisonRow, SavedPassage } from './api/client'

/** The passages a table cites, in order of first use. */
export function citedPassages<T extends SavedPassage>(rows: ComparisonRow[], passages: T[]): T[] {
  const byId = new Map(passages.map((passage) => [passage.passage_id, passage]))
  const ids = new Set(rows.flatMap((row) => row.cells.flatMap((cell) => cell.cited_passage_ids)))
  return [...ids].map((id) => byId.get(id)).filter((passage): passage is T => Boolean(passage))
}
