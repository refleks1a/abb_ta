import type { ComparedCard, ComparisonRow, SavedPassage } from './api/client'
import { citedPassages } from './citations'

/**
 * Cards side by side, one row per attribute. A cell without a source holds the server's
 * sentence saying the data does not state it. Each cell's numbers open its saved passages.
 */
export function ComparisonTable({
  cards,
  rows,
  passages,
  onOpen,
}: {
  cards: ComparedCard[]
  rows: ComparisonRow[]
  passages: SavedPassage[]
  onOpen: (passage: SavedPassage) => void
}) {
  // Sources are numbered by first use across the table, as the list below it shows them.
  const cited = citedPassages(rows, passages)
  const numbers = new Map(cited.map((passage, index) => [passage.passage_id, index + 1]))
  return (
    <div className="comparison">
      <table>
        <thead>
          <tr>
            <td />
            {cards.map((card) => (
              <th scope="col" key={card.card_id}>
                {card.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${index}-${row.attribute}`}>
              <th scope="row">{row.attribute}</th>
              {row.cells.map((cell, column) => (
                <td
                  key={cards[column]?.card_id ?? column}
                  className={cell.cited_passage_ids.length === 0 ? 'unknown' : undefined}
                >
                  {cell.text}{' '}
                  {cell.cited_passage_ids.map((id) => {
                    const passage = cited.find((item) => item.passage_id === id)
                    return passage ? (
                      <button
                        key={id}
                        type="button"
                        className="cite"
                        title={passage.page_title}
                        aria-label={`Source ${numbers.get(id)}: ${passage.page_title}`}
                        onClick={() => onOpen(passage)}
                      >
                        {numbers.get(id)}
                      </button>
                    ) : null
                  })}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
