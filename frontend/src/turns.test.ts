import { expect, test } from 'vitest'
import type { RecentQuestion, SavedPassage } from './api/client'
import { storedTurn } from './turns'

const passage = (id: string): SavedPassage => ({
  passage_id: id,
  dataset_id: 'd',
  passage_type: 'prose',
  heading_path: [],
  text: id,
  page_url: 'https://abb-bank.az/',
  page_title: 'ABB',
  language: 'az',
  collected_at: '2026-12-20T00:00:00Z',
})

const message = (change: Partial<RecentQuestion>): RecentQuestion => ({
  message_id: 'm',
  conversation_id: 'c',
  asked_at: '2026-12-20T00:00:00Z',
  question: 'Komissiya?',
  answer: '',
  outcome: 'answered',
  first_text_ms: 1000,
  cited_passage_ids: [],
  redactions: [],
  error: null,
  comparison: null,
  options: [],
  ...change,
})

const numbers = (turn: ReturnType<typeof storedTurn>) =>
  turn.sources.map((source) => [source.number, source.passage_id])

test('a stored answer keeps the numbers its citations were written with', () => {
  const stored = message({ answer: '2,5% [4]. Pulsuz [2, 4].', cited_passage_ids: ['a', 'b'] })
  expect(numbers(storedTurn(1, stored, [passage('b'), passage('a')]))).toEqual([
    [4, 'a'],
    [2, 'b'],
  ])
})

test('a citation is never linked by guessing', () => {
  // [9] was not a source, so the counts differ: no number of the text may open a passage.
  const stored = message({ answer: '2,5% [4]. Pulsuz [9].', cited_passage_ids: ['a'] })
  expect(numbers(storedTurn(1, stored, [passage('a')]))).toEqual([[1001, 'a']])
})

test('a stored reply says which guardrail gave it', () => {
  expect(storedTurn(1, message({ outcome: 'declined' }), []).guardrail).toBe('moderation')
  expect(storedTurn(1, message({ outcome: 'not_found' }), []).guardrail).toBe('no_source')
  expect(storedTurn(1, message({}), []).guardrail).toBeNull()
})
