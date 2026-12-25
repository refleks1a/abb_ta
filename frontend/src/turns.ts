import {
  type ComparedCard,
  type ComparisonRow,
  type Guardrail,
  type Outcome,
  type PlacesEvent,
  type RecentQuestion,
  type Redaction,
  type SavedPassage,
  type Source,
} from './api/client'

/** What the server is doing, then how the turn ended. */
export const WORKING = {
  searching: 'Searching the saved pages…',
  listing: 'Listing the cards…',
  comparing: 'Comparing the cards…',
  locating: 'Looking through the branches and ATMs…',
  writing: 'Writing…',
} as const
export type Stage = keyof typeof WORKING | 'done' | 'stopped' | 'failed'

export type Turn = {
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
  /** Whether the server has the question, and so will record how it ends. */
  stored: boolean
  /** What the API removed from the question before storing or sending it. */
  redactions: Redaction[]
  /** The guardrail that replaced the reply, if one did. */
  guardrail: Guardrail | null
  error?: string
}

export const CITATION = /(\[\d{1,3}(?:\s*[,;]\s*\d{1,3})*\])/

export const newTurn = (key: number, question: string, stage: Stage): Turn => ({
  key,
  question,
  answer: '',
  stage,
  sources: [],
  query: null,
  cards: [],
  rows: [],
  places: null,
  asksLocation: false,
  options: [],
  cited: [],
  answerFound: null,
  stored: false,
  redactions: [],
  guardrail: null,
})

/** The guardrail that each of these outcomes comes from. */
const GUARDRAILS: Partial<Record<Outcome, Guardrail>> = {
  declined: 'moderation',
  not_found: 'no_source',
}

/** A stored question as a turn of the chat, with the passages it cites. */
export function storedTurn(key: number, message: RecentQuestion, passages: SavedPassage[]): Turn {
  const stage: Stage =
    message.outcome === 'stopped' ? 'stopped' : message.outcome === 'failed' ? 'failed' : 'done'
  return {
    ...newTurn(key, message.question, stage),
    answer: message.comparison ? '' : message.answer,
    cards: message.comparison?.cards ?? [],
    rows: message.comparison?.rows ?? [],
    options: message.options,
    cited: message.cited_passage_ids,
    sources: numbered(message, passages),
    answerFound: message.outcome === 'answered',
    stored: true,
    redactions: message.redactions,
    guardrail: GUARDRAILS[message.outcome] ?? null,
    error: message.error ?? undefined,
  }
}

/**
 * The stored citations are in order of first use, as the numbers in the answer are. When
 * their counts differ, a number has no known passage, and guessing could link a wrong one.
 */
export function numbered(message: RecentQuestion, passages: SavedPassage[]): Source[] {
  const used = [
    ...new Set(
      message.answer
        .split(CITATION)
        .filter((part) => CITATION.test(part))
        .flatMap((part) => part.slice(1, -1).split(/[,;]/).map((value) => Number(value.trim()))),
    ),
  ]
  const exact = used.length === message.cited_passage_ids.length
  return message.cited_passage_ids.flatMap((id, index) => {
    const passage = passages.find((item) => item.passage_id === id)
    // Without exact numbers the sources are still listed, numbered from 1001, out of the
    // answer's reach.
    const number = exact ? (used[index] ?? index + 1) : 1001 + index
    return passage ? [{ ...passage, number, score: 0 }] : []
  })
}
