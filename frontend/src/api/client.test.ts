import { beforeEach, expect, test, vi } from 'vitest'
import { useStorage } from '../testStorage'
import { ApiError, askQuestion, fetchNewestQuestions } from './client'

beforeEach(() => {
  useStorage()
})

/** A response whose body arrives in pieces of `size` bytes, wherever that cuts. */
function streamed(text: string, size: number): Response {
  const bytes = new TextEncoder().encode(text)
  const body = new ReadableStream({
    start(controller) {
      for (let i = 0; i < bytes.length; i += size) controller.enqueue(bytes.slice(i, i + size))
      controller.close()
    },
  })
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
}

test.each([1, 7, 10_000])('events are read whole from pieces of %i bytes', async (size) => {
  const frames =
    'event: status\ndata: {"stage":"writing","query":null}\n\n' +
    'event: delta\ndata: {"text":"Güzəşt "}\n\n' +
    'event: later\ndata: {"unknown":true}\n\n' +
    'event: delta\ndata: {"text":"müddəti\\n\\n60 gün [1]"}\n\n'
  vi.stubGlobal('fetch', async () => streamed(frames, size))
  const seen: string[] = []
  await askQuestion(
    'c1',
    'Güzəşt müddəti?',
    { status: ({ stage }) => seen.push(stage), delta: ({ text }) => seen.push(text) },
    new AbortController().signal,
  )
  expect(seen).toEqual(['writing', 'Güzəşt ', 'müddəti\n\n60 gün [1]'])
})

test("a refusal carries the server's reason", async () => {
  const detail = 'The RAG service is unavailable.'
  vi.stubGlobal('fetch', async () => Response.json({ detail }, { status: 502 }))
  const asked = askQuestion('c1', 'SWIFT?', {}, new AbortController().signal)
  await expect(asked).rejects.toEqual(new ApiError(502, detail))
})

test('more than 100 questions are read page by page', async () => {
  const all = Array.from({ length: 130 }, (_, i) => ({ message_id: `m${i}` }))
  const limits: string[] = []
  vi.stubGlobal('fetch', async (path: string) => {
    const params = new URL(path, 'http://page').searchParams
    const start = all.findIndex((one) => one.message_id === params.get('before')) + 1
    limits.push(params.get('limit')!)
    const questions = all.slice(start, start + Number(params.get('limit')))
    const last = questions.at(-1)?.message_id
    const more = start + questions.length < all.length
    return Response.json({ questions, next_before: more ? last : null })
  })
  const page = await fetchNewestQuestions([], 120)
  expect(limits).toEqual(['100', '20'])
  expect(page.questions).toEqual(all.slice(0, 120))
  expect(page.next_before).toBe('m119')
})
