import { Fragment, useEffect, useState } from 'react'
import {
  fetchPassage,
  fetchNewestQuestions,
  type Outcome,
  type RecentQuestion,
  type SavedPassage,
} from './api/client'
import { ComparisonTable } from './ComparisonTable'
import { OUTCOMES } from './outcomes'
import { SourcePanel } from './SourcePanel'
import { numbered } from './turns'

const PAGE = 10
const FILTERS: (Outcome | 'all')[] = [
  'all',
  'answered',
  'not_found',
  'declined',
  'clarified',
  'stopped',
  'failed',
  'in_progress',
]
const SHORT: Record<Outcome | 'all', string> = {
  all: 'All',
  answered: 'Answered',
  not_found: 'Not found',
  declined: 'Declined',
  clarified: 'Asked back',
  stopped: 'Stopped',
  failed: 'Failed',
  in_progress: 'In progress',
}

const TIME = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

/**
 * The stored questions and answers, newest first: an operator's view of every interaction.
 * `refresh` changes after each answer and while answers are still being recorded.
 */
export function RecentQuestions({ refresh }: { refresh: number }) {
  const [filter, setFilter] = useState<Outcome | 'all'>('all')
  const [rows, setRows] = useState<RecentQuestion[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [shown, setShown] = useState(PAGE)
  const [error, setError] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [expanded, setExpanded] = useState<string | null>(null)
  const [open, setOpen] = useState<SavedPassage | null>(null)

  // Reload as many rows as are on screen, so a refresh does not fold pages already opened.
  useEffect(() => {
    let cancelled = false
    fetchNewestQuestions(filter === 'all' ? [] : [filter], shown)
      .then((page) => {
        if (cancelled) return
        setRows(page.questions)
        setNext(page.next_before ?? null)
        setError(null)
        setLoaded(true)
      })
      .catch((reason: unknown) => !cancelled && setError(String(reason)))
    return () => {
      cancelled = true
    }
  }, [filter, refresh, shown])

  const choose = (value: Outcome | 'all') => {
    setFilter(value)
    setShown(PAGE)
    setExpanded(null)
  }

  return (
    <div className="recent">
      <h3>Recent questions</h3>
      <div role="group" aria-label="Show outcome" className="filters">
        {FILTERS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={filter === value}
            onClick={() => choose(value)}
          >
            {SHORT[value]}
          </button>
        ))}
      </div>
      {error && <p className="error">{error}</p>}
      {!loaded && !error && <p className="muted">Loading questions…</p>}
      {loaded && rows.length === 0 && (
        <p className="muted">
          {filter === 'all' ? 'No questions yet.' : `No questions with the outcome “${SHORT[filter]}”.`}
        </p>
      )}
      {rows.length > 0 && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Asked</th>
                <th scope="col">Question</th>
                <th scope="col">Outcome</th>
                <th scope="col" title="From asking to the first words of the answer">
                  First words
                </th>
                <th scope="col">Answer</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <Fragment key={row.message_id}>
                  <tr className={expanded === row.message_id ? 'open' : undefined}>
                    <td className="time">{TIME.format(new Date(row.asked_at))}</td>
                    <td className="clip">
                      <button
                        type="button"
                        className="link"
                        aria-expanded={expanded === row.message_id}
                        onClick={() =>
                          setExpanded(expanded === row.message_id ? null : row.message_id)
                        }
                      >
                        {row.question}
                      </button>
                    </td>
                    <td>
                      <OutcomeTag outcome={row.outcome} />
                    </td>
                    <td className="number">
                      {row.first_text_ms == null ? '–' : `${(row.first_text_ms / 1000).toFixed(1)} s`}
                    </td>
                    <td className="clip muted">{firstLine(row)}</td>
                  </tr>
                  {expanded === row.message_id && (
                    <tr className="detail">
                      <td colSpan={5}>
                        <Detail row={row} onOpen={setOpen} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {next && (
        <button type="button" className="quiet more" onClick={() => setShown(shown + PAGE)}>
          Load more
        </button>
      )}
      <SourcePanel passage={open} onClose={() => setOpen(null)} />
    </div>
  )
}

function OutcomeTag({ outcome }: { outcome: Outcome }) {
  const { color } = OUTCOMES[outcome]
  return (
    <span className="outcome">
      {color && <span className="swatch" style={{ background: color }} aria-hidden />}
      {SHORT[outcome]}
    </span>
  )
}

/** The answer's first line, the failure reason when there is no answer, or a dash. */
function firstLine(row: RecentQuestion): string {
  const text = row.answer.trim() || row.error || '–'
  return text.split('\n')[0] ?? '–'
}

/** The cited passages under the numbers that the answer, or the table above, gives them. */
function sourcesOf(row: RecentQuestion, passages: SavedPassage[]) {
  if (!row.comparison) return numbered(row, passages)
  return passages.map((passage, index) => ({ ...passage, number: index + 1 }))
}

/** The full question and answer, with the cited passages as buttons. */
function Detail({ row, onOpen }: { row: RecentQuestion; onOpen: (passage: SavedPassage) => void }) {
  const [passages, setPassages] = useState<SavedPassage[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    if (row.cited_passage_ids.length === 0) return
    // A passage that cannot be read is left out; the others are still worth showing.
    void Promise.allSettled(row.cited_passage_ids.map(fetchPassage)).then((found) => {
      if (cancelled) return
      setPassages(found.flatMap((one) => (one.status === 'fulfilled' ? [one.value] : [])))
      if (found.some((one) => one.status === 'rejected')) setError('Some sources could not be read.')
    })
    return () => {
      cancelled = true
    }
  }, [row.cited_passage_ids])

  return (
    <div className="recent-detail">
      <p className="question">{row.question}</p>
      {row.comparison ? (
        <ComparisonTable
          cards={row.comparison.cards}
          rows={row.comparison.rows}
          passages={passages ?? []}
          onOpen={onOpen}
        />
      ) : (
        row.answer && <p className="answer-text">{row.answer}</p>
      )}
      {row.options.length > 0 && <p className="note">Offered: {row.options.join(' · ')}</p>}
      {row.error && <p className="note error">{row.error}</p>}
      {row.redactions.length > 0 && (
        <p className="note">Sensitive numbers were removed from this question before it was saved.</p>
      )}
      {error && <p className="note error">{error}</p>}
      {passages && (
        <ul className="sources">
          {sourcesOf(row, passages).map((passage) => (
            <li key={passage.passage_id}>
              <button type="button" className="link" onClick={() => onOpen(passage)}>
                {/* Above 1000, its number in the answer is not known. */}
                {passage.number > 1000 ? 'Source: ' : `[${passage.number}] `}
                {[passage.page_title, ...passage.heading_path].join(' › ')}
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="muted small">
        Conversation {row.conversation_id.slice(0, 8)} · message {row.message_id.slice(0, 8)}
      </p>
    </div>
  )
}
