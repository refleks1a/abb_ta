import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  askQuestion,
  createConversation,
  type Location,
  type SavedPassage,
} from './api/client'
import { ComparePicker } from './ComparePicker'
import type { Opened } from './MyConversations'
import { SourcePanel } from './SourcePanel'
import { newTurn, type Turn, WORKING } from './turns'
import { TurnView } from './TurnView'

/**
 * Questions and streamed answers over one ready snapshot. A conversation is created on the
 * first question and pinned to that snapshot; "New conversation" starts another. `resumed` is
 * an earlier conversation to go on with.
 */
export function Chat({
  datasetId,
  resumed,
  onAnswered,
}: {
  datasetId: string | null
  resumed: Opened | null
  onAnswered: () => void
}) {
  const [conversationId, setConversationId] = useState<string | null>(
    resumed?.item.conversation_id ?? null,
  )
  const [turns, setTurns] = useState<Turn[]>(resumed?.turns ?? [])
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
      newTurn(key, text, extra.compare ? 'comparing' : 'searching'),
    ])
    const abort = new AbortController()
    controller.current = abort
    try {
      const current = conversationId ?? (await createConversation(datasetId)).conversation_id
      setConversationId(current)
      await askQuestion(
        current,
        text,
        {
          // The question as stored: card numbers and IBANs are already removed.
          message: (message) =>
            update(key, () => ({
              question: message.question,
              redactions: message.redactions ?? [],
              stored: true,
            })),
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
    setConversationId(null)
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
          // Names alone show no language, so the table comes in that of the conversation.
          void ask(comparisonOf(first.name, second.name, turns.length > 0), {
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
      {conversationId && (
        <p className="muted small">
          This conversation stays pinned to the snapshot it started with, even if a newer one is
          uploaded.
        </p>
      )}
      <SourcePanel passage={open} onClose={() => setOpen(null)} />
    </div>
  )
}

function comparisonOf(first: string, second: string, inConversation: boolean): string {
  return inConversation ? `${first} – ${second}` : `Compare ${first} and ${second}`
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return error instanceof Error ? error.message : String(error)
}
