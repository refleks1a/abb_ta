import { type FormEvent, useEffect, useState } from 'react'
import { type CardSummary, fetchCards } from './api/client'

/** Two card pickers that start a comparison, without having to phrase the question. */
export function ComparePicker({
  datasetId,
  disabled,
  onCompare,
}: {
  datasetId: string
  disabled: boolean
  onCompare: (first: CardSummary, second: CardSummary) => void
}) {
  const [cards, setCards] = useState<CardSummary[]>([])
  const [picked, setPicked] = useState<[string, string]>(['', ''])

  useEffect(() => {
    let cancelled = false
    // Without its card list the picker stays hidden; the chat can still compare cards.
    fetchCards(datasetId)
      .then((list) => !cancelled && setCards(list.cards))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [datasetId])

  if (cards.length < 2) return null
  const [first, second] = picked.map((id) => cards.find((card) => card.card_id === id))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (first && second) onCompare(first, second)
  }
  return (
    <form className="picker" onSubmit={submit}>
      <div className="row">
        {([0, 1] as const).map((slot) => (
          <select
            key={slot}
            aria-label={slot === 0 ? 'First card' : 'Second card'}
            value={picked[slot]}
            onChange={(event) =>
              setPicked(slot === 0 ? [event.target.value, picked[1]] : [picked[0], event.target.value])
            }
          >
            <option value="">{slot === 0 ? 'Compare a card…' : '…with another card'}</option>
            {(['credit', 'debit'] as const).map((type) => (
              <optgroup key={type} label={type === 'credit' ? 'Credit cards' : 'Debit cards'}>
                {cards
                  .filter((card) => card.card_type === type)
                  .map((card) => (
                    <option
                      key={card.card_id}
                      value={card.card_id}
                      disabled={card.card_id === picked[slot === 0 ? 1 : 0]}
                    >
                      {card.name}
                    </option>
                  ))}
              </optgroup>
            ))}
          </select>
        ))}
        <button type="submit" disabled={disabled || !first || !second}>
          Compare
        </button>
      </div>
    </form>
  )
}
