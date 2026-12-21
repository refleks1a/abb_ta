import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  askQuestion,
  createConversation,
  type ConversationSummary,
  type SavedPassage,
  type Source,
} from './api/client'

type Stage = 'searching' | 'writing' | 'done' | 'stopped' | 'failed'

type Turn = {
  key: number
  question: string
  answer: string
  stage: Stage
  sources: Source[]
  cited: string[]
  answerFound: boolean | null
  error?: string
}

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
  const busy = turns.some((turn) => turn.stage === 'searching' || turn.stage === 'writing')

  useEffect(() => () => controller.current?.abort(), [])

  const update = useCallback((key: number, change: (turn: Turn) => Partial<Turn>) => {
    setTurns((all) => all.map((turn) => (turn.key === key ? { ...turn, ...change(turn) } : turn)))
  }, [])

  const ask = async (event: FormEvent) => {
    event.preventDefault()
    const text = question.trim()
    if (!text || busy || !datasetId) return
    const key = nextKey.current++
    setQuestion('')
    setTurns((all) => [
      ...all,
      { key, question: text, answer: '', stage: 'searching', sources: [], cited: [], answerFound: null },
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
          status: ({ stage }) => update(key, () => ({ stage })),
          sources: ({ sources }) => update(key, () => ({ sources })),
          delta: ({ text: piece }) => update(key, (turn) => ({ answer: turn.answer + piece })),
          done: (done) =>
            update(key, () => ({
              stage: 'done',
              cited: done.cited_passage_ids,
              answerFound: done.answer_found,
            })),
          error: ({ message }) => update(key, () => ({ stage: 'failed', error: message })),
        },
        abort.signal,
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
          Ask about ABB products, fees, branches or ATMs, in Azerbaijani, English or Russian.
          Answers cite the saved pages they come from.
        </p>
      )}
      {turns.map((turn) => (
        <TurnView key={turn.key} turn={turn} onOpen={setOpen} />
      ))}
      <form className="ask" onSubmit={(event) => void ask(event)}>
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

function TurnView({ turn, onOpen }: { turn: Turn; onOpen: (passage: SavedPassage) => void }) {
  const byNumber = new Map(turn.sources.map((source) => [source.number, source]))
  const cited = turn.cited
    .map((id) => turn.sources.find((source) => source.passage_id === id))
    .filter((source): source is Source => Boolean(source))
  return (
    <article className="turn">
      <p className="question">{turn.question}</p>
      <div className="answer" aria-live="polite">
        {turn.answer ? <AnswerText text={turn.answer} sources={byNumber} onOpen={onOpen} /> : null}
        {turn.stage === 'searching' && <span className="muted">Searching the saved pages…</span>}
        {turn.stage === 'writing' && !turn.answer && <span className="muted">Writing…</span>}
      </div>
      {turn.stage === 'stopped' && <p className="note">Stopped. The partial answer is saved as interrupted.</p>}
      {turn.stage === 'failed' && <p className="note error">{turn.error ?? 'The answer failed.'}</p>}
      {turn.stage === 'done' && turn.answerFound === false && (
        <p className="note">No source in the uploaded data supports an answer.</p>
      )}
      {cited.length > 0 && (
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

function SourcePanel({ passage, onClose }: { passage: SavedPassage | null; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    if (!element) return
    if (passage && !element.open) element.showModal()
    if (!passage && element.open) element.close()
  }, [passage])
  return (
    <dialog ref={dialog} className="source" onClose={onClose}>
      {passage && (
        <>
          <h3>{passage.page_title}</h3>
          {passage.heading_path.length > 0 && (
            <p className="muted">{passage.heading_path.join(' › ')}</p>
          )}
          <blockquote>{passage.text}</blockquote>
          <p className="muted small">
            Saved text, collected {new Date(passage.collected_at).toLocaleDateString()} ·{' '}
            {passage.language}. The live page may have changed since.
          </p>
          <div className="actions">
            <a href={passage.page_url} target="_blank" rel="noreferrer">
              Open the live page
            </a>
            <button type="button" className="quiet" onClick={onClose}>
              Close
            </button>
          </div>
        </>
      )}
    </dialog>
  )
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return error instanceof Error ? error.message : String(error)
}
