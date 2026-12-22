import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  askQuestion,
  type ComparedCard,
  type ComparisonRow,
  createConversation,
  type ConversationSummary,
  type Guardrail,
  type Location,
  type PlacesEvent,
  type Redaction,
  type SavedPassage,
  type Source,
} from './api/client'
import { ComparePicker } from './ComparePicker'
import { citedPassages } from './citations'
import { ComparisonTable } from './ComparisonTable'
import { PlacesList } from './PlacesList'
import { ShareLocation } from './ShareLocation'
import { SourcePanel } from './SourcePanel'

/** What the server is doing, then how the turn ended. */
const WORKING = {
  searching: 'Searching the saved pages…',
  listing: 'Listing the cards…',
  comparing: 'Comparing the cards…',
  locating: 'Looking through the branches and ATMs…',
  writing: 'Writing…',
} as const
type Stage = keyof typeof WORKING | 'done' | 'stopped' | 'failed'

type Turn = {
  key: number
  question: string
  answer: string
  stage: Stage
  sources: Source[]
  /** The model's own query, when it searches again. */
  query: string | null
  /** A comparison's columns, and its rows as they arrive. */
  cards: ComparedCard[]
  rows: ComparisonRow[]
  /** Branches or ATMs, when that is the reply. */
  places: PlacesEvent | null
  /** The reply asks where to look. */
  asksLocation: boolean
  /** The products offered when the reply asks which one was meant. */
  options: string[]
  cited: string[]
  answerFound: boolean | null
  /** What the API removed from the question before storing or sending it. */
  redactions: Redaction[]
  /** The guardrail that replaced the reply, if one did. */
  guardrail: Guardrail | null
  error?: string
}

const REMOVED: Record<Redaction, string> = { card_number: 'a card number', iban: 'an IBAN' }

const CITATION = /(\[\d{1,3}(?:\s*[,;]\s*\d{1,3})*\])/

/**
 * Questions and streamed answers over one ready snapshot. A conversation is created on the
 * first question and pinned to that snapshot; "New conversation" starts another.
 */
export function Chat({
  datasetId,
  onAnswered,
}: {
  datasetId: string | null
  onAnswered: () => void
}) {
  const [conversation, setConversation] = useState<ConversationSummary | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [question, setQuestion] = useState('')
  const [open, setOpen] = useState<SavedPassage | null>(null)
  const controller = useRef<AbortController | null>(null)
  const nextKey = useRef(0)
  const busy = turns.some((turn) => turn.stage in WORKING)

  useEffect(() => () => controller.current?.abort(), [])

  const update = useCallback((key: number, change: (turn: Turn) => Partial<Turn>) => {
    setTurns((all) => all.map((turn) => (turn.key === key ? { ...turn, ...change(turn) } : turn)))
  }, [])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const text = question.trim()
    if (!text || busy) return
    setQuestion('')
    void ask(text)
  }

  /**
   * `compare` holds the IDs of cards to compare directly, from the pickers; `location` the
   * user's position, shared for this question only.
   */
  const ask = async (text: string, extra: { compare?: string[]; location?: Location } = {}) => {
    if (busy || !datasetId) return
    const key = nextKey.current++
    setTurns((all) => [
      ...all,
      {
        key,
        question: text,
        answer: '',
        stage: extra.compare ? 'comparing' : 'searching',
        sources: [],
        query: null,
        cards: [],
        rows: [],
        places: null,
        asksLocation: false,
        options: [],
        cited: [],
        answerFound: null,
        redactions: [],
        guardrail: null,
      },
    ])
    const abort = new AbortController()
    controller.current = abort
    try {
      const current = conversation ?? (await createConversation(datasetId))
      setConversation(current)
      await askQuestion(
        current.conversation_id,
        text,
        {
          // The question as stored: card numbers and IBANs are already removed.
          message: (message) =>
            update(key, () => ({ question: message.question, redactions: message.redactions ?? [] })),
          // Text streamed before the model turned to a tool is not part of the reply.
          status: ({ stage, query }) =>
            update(key, () => (stage === 'writing' ? { stage } : { stage, query, answer: '' })),
          sources: ({ sources }) => update(key, () => ({ sources })),
          delta: ({ text: piece }) => update(key, (turn) => ({ answer: turn.answer + piece })),
          comparison: ({ cards }) => update(key, () => ({ cards, rows: [] })),
          row: (row) => update(key, (turn) => ({ rows: [...turn.rows, row] })),
          places: (places) => update(key, () => ({ places })),
          // A guardrail's fixed sentence replaces whatever was streamed.
          done: (done) =>
            update(key, (turn) => ({
              stage: 'done',
              cited: done.cited_passage_ids,
              answerFound: done.answer_found,
              guardrail: done.guardrail ?? null,
              answer: done.replacement ?? turn.answer,
              cards: done.replacement ? [] : turn.cards,
              options: done.options ?? [],
              asksLocation: done.reply_type === 'location_request',
            })),
          error: ({ message }) => update(key, () => ({ stage: 'failed', error: message })),
        },
        abort.signal,
        extra,
      )
      // A stream that closes without `done` or `error` did not finish.
      update(key, (turn) =>
        turn.stage === 'done' || turn.stage === 'failed'
          ? {}
          : { stage: 'failed', error: 'The answer stopped unexpectedly.' },
      )
    } catch (error) {
      if (abort.signal.aborted) update(key, () => ({ stage: 'stopped' }))
      else update(key, () => ({ stage: 'failed', error: errorText(error) }))
    } finally {
      controller.current = null
      onAnswered()
    }
  }

  const restart = () => {
    controller.current?.abort()
    setConversation(null)
    setTurns([])
  }

  if (!datasetId) {
    return <p className="muted">The chat opens when your uploaded dataset is indexed.</p>
  }
  return (
    <div className="chat">
      {turns.length === 0 && (
        <p className="muted">
          Ask about ABB products, fees, branches or ATMs, in Azerbaijani, English or Russian, or
          pick two cards to compare. Answers cite the saved pages they come from, and you can
          ask follow-up questions.
        </p>
      )}
      <ComparePicker
        datasetId={datasetId}
        disabled={busy}
        onCompare={(first, second) =>
          void ask(`Compare ${first.name} and ${second.name}`, {
            compare: [first.card_id, second.card_id],
          })
        }
      />
      {turns.map((turn, index) => (
        <TurnView
          key={turn.key}
          turn={turn}
          onOpen={setOpen}
          // Only the latest question can still be answered with a click.
          onPick={index === turns.length - 1 ? (option) => void ask(option) : undefined}
          onLocation={
            index === turns.length - 1
              ? (location) => void ask(turn.question, { location })
              : undefined
          }
        />
      ))}
      <form className="ask" onSubmit={submit}>
        <textarea
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              event.currentTarget.form?.requestSubmit()
            }
          }}
          placeholder="TamKart Classic kredit kartında komissiya nə qədərdir?"
          aria-label="Question"
          rows={2}
          maxLength={2000}
        />
        <div className="actions">
          {busy ? (
            <button type="button" onClick={() => controller.current?.abort()}>
              Stop
            </button>
          ) : (
            <button type="submit" disabled={!question.trim()}>
              Ask
            </button>
          )}
          {turns.length > 0 && (
            <button type="button" className="quiet" onClick={restart}>
              New conversation
            </button>
          )}
        </div>
      </form>
      {conversation && (
        <p className="muted small">
          This conversation stays pinned to the snapshot it started with, even if a newer one is
          uploaded.
        </p>
      )}
      <SourcePanel passage={open} onClose={() => setOpen(null)} />
    </div>
  )
}

function TurnView({
  turn,
  onOpen,
  onPick,
  onLocation,
}: {
  turn: Turn
  onOpen: (passage: SavedPassage) => void
  onPick?: (option: string) => void
  onLocation?: (location: Location) => void
}) {
  const byNumber = new Map(turn.sources.map((source) => [source.number, source]))
  const comparison = turn.cards.length > 0
  // A table numbers its sources by first use; an answer keeps the numbers it was written with.
  const cited = comparison
    ? citedPassages(turn.rows, turn.sources).map((source, index) => ({ ...source, number: index + 1 }))
    : turn.cited
        .map((id) => turn.sources.find((source) => source.passage_id === id))
        .filter((source): source is Source => Boolean(source))
  const working = turn.stage in WORKING ? WORKING[turn.stage as keyof typeof WORKING] : null
  return (
    <article className="turn">
      <p className="question">{turn.question}</p>
      {turn.redactions.length > 0 && (
        <p className="note warn" role="status">
          Removed {turn.redactions.map((kind) => REMOVED[kind]).join(' and ')} before saving or
          sending your question. Never share card details or account numbers here.
        </p>
      )}
      <div className="answer" aria-live="polite">
        {turn.answer ? <AnswerText text={turn.answer} sources={byNumber} onOpen={onOpen} /> : null}
        {turn.rows.length > 0 && comparison && (
          <ComparisonTable
            cards={turn.cards}
            rows={turn.rows}
            passages={turn.sources}
            onOpen={onOpen}
          />
        )}
        {turn.places && (
          <PlacesList found={turn.places} passages={turn.sources} onOpen={onOpen} />
        )}
        {working && !turn.answer && !turn.places && (
          <span className="muted">
            {turn.stage === 'searching' && turn.query ? `Searching again: “${turn.query}”…` : working}
          </span>
        )}
      </div>
      {turn.stage === 'done' && turn.options.length > 0 && (
        <div className="options" role="group" aria-label="Which one do you mean?">
          {turn.options.map((option) => (
            <button key={option} type="button" disabled={!onPick} onClick={() => onPick?.(option)}>
              {option}
            </button>
          ))}
        </div>
      )}
      {turn.stage === 'done' && turn.asksLocation && (
        <ShareLocation disabled={!onLocation} onLocation={(location) => onLocation?.(location)} />
      )}
      {turn.stage === 'stopped' && <p className="note">Stopped. The partial answer is saved as interrupted.</p>}
      {turn.stage === 'failed' && <p className="note error">{turn.error ?? 'The answer failed.'}</p>}
      {turn.stage === 'done' && turn.guardrail === 'no_source' && (
        <p className="note">The reply cited no saved page, so a fixed sentence replaced it.</p>
      )}
      {turn.stage === 'done' && turn.guardrail === 'moderation' && (
        <p className="note">Declined by the content check; the question was not answered.</p>
      )}
      {cited.length > 0 && !turn.places && (
        <ul className="sources">
          {cited.map((source) => (
            <li key={source.passage_id}>
              <button type="button" className="link" onClick={() => onOpen(source)}>
                [{source.number}] {[source.page_title, ...source.heading_path].join(' › ')}
              </button>
            </li>
          ))}
        </ul>
      )}
    </article>
  )
}

/** Answer text with each [n] that names a sent source turned into a button. */
function AnswerText({
  text,
  sources,
  onOpen,
}: {
  text: string
  sources: Map<number, Source>
  onOpen: (passage: SavedPassage) => void
}) {
  return (
    <p className="answer-text">
      {text.split(CITATION).map((part, index) => {
        if (!CITATION.test(part)) return part
        const numbers = part.slice(1, -1).split(/[,;]/).map((n) => Number(n.trim()))
        return numbers.map((number) => {
          const source = sources.get(number)
          return source ? (
            <button
              key={`${index}-${number}`}
              type="button"
              className="cite"
              title={source.page_title}
              onClick={() => onOpen(source)}
            >
              {number}
            </button>
          ) : null
        })
      })}
    </p>
  )
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return error instanceof Error ? error.message : String(error)
}
