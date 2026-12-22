import type { Outcome } from './api/client'

/**
 * What became of a question, as the chart, its legend and the table name it. Colors are the
 * categorical slots 1–6 in their fixed order, so a color always means the same outcome.
 * Questions still being answered have no color: they are counted, never drawn.
 */
export const OUTCOMES: Record<Outcome, { label: string; color: string | null }> = {
  answered: { label: 'Answered with a source', color: 'var(--series-1)' },
  not_found: { label: 'Not found in the data', color: 'var(--series-2)' },
  stopped: { label: 'Stopped by the user', color: 'var(--series-3)' },
  failed: { label: 'Failed', color: 'var(--series-4)' },
  declined: { label: 'Declined by the content check', color: 'var(--series-5)' },
  clarified: { label: 'Asked back for a detail', color: 'var(--series-6)' },
  in_progress: { label: 'In progress', color: null },
}
