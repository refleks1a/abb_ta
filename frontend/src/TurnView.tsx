import type { Location, Redaction, SavedPassage, Source } from './api/client'
import { citedPassages } from './citations'
import { ComparisonTable } from './ComparisonTable'
import { PlacesList } from './PlacesList'
import { ShareLocation } from './ShareLocation'
import { CITATION, type Turn, WORKING } from './turns'

const REMOVED: Record<Redaction, string> = { card_number: 'a card number', iban: 'an IBAN' }

/**
 * One question and its reply. `onPick` and `onLocation` are given for the latest question of a
 * live chat, the only one that can still be answered with a click.
 */
export function TurnView({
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
      {/* Busy while it is written, so that a screen reader waits for the whole reply. */}
      <div className="answer" aria-live="polite" aria-busy={working !== null}>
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
      {turn.stage === 'stopped' && <p className="note">Stopped.{turn.stored && ' The partial answer is saved as interrupted.'}</p>}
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
