import { identityHeaders } from '../session'
import type { components } from './schema'

export type ReadinessReport = components['schemas']['ReadinessReport']
export type SnapshotList = components['schemas']['SnapshotList']
export type SnapshotSummary = components['schemas']['SnapshotSummary']
export type SearchResponse = components['schemas']['SearchResponse']
export type SearchHit = components['schemas']['SearchHit']
export type ConversationSummary = components['schemas']['ConversationSummary']
export type SavedPassage = components['schemas']['SavedPassage']
export type Source = components['schemas']['Source']
export type InteractionStats = components['schemas']['InteractionStats']
export type InteractionBucket = components['schemas']['InteractionBucket']
export type Guardrail = components['schemas']['Guardrail']
export type Redaction = components['schemas']['Redaction']
export type Outcome = components['schemas']['Outcome']
export type RecentQuestion = components['schemas']['RecentQuestion']
export type ComparedCard = components['schemas']['ComparedCard']
export type ComparisonRow = components['schemas']['RowEvent']
export type CardSummary = components['schemas']['CardSummary']
export type Place = components['schemas']['Place']
export type PlacesEvent = components['schemas']['PlacesEvent']
export type Location = components['schemas']['Location']
export type CardList = components['schemas']['CardList']
export type AppConfig = components['schemas']['AppConfig']
export type FirebaseConfig = components['schemas']['FirebaseConfig']
export type RefreshJob = components['schemas']['RefreshJob']
export type RefreshStatus = components['schemas']['RefreshStatus']
export type Me = components['schemas']['Me']
export type ConversationItem = components['schemas']['ConversationItem']
export type ConversationList = components['schemas']['ConversationList']
export type ConversationDetail = components['schemas']['ConversationDetail']
export type RecentQuestions = components['schemas']['RecentQuestions']

/** Events of an answer stream, by SSE event name (see `abb_contracts.chat`). */
export type AnswerEvents = {
  message: components['schemas']['MessageEvent']
  status: components['schemas']['StatusEvent']
  sources: components['schemas']['SourcesEvent']
  delta: components['schemas']['DeltaEvent']
  comparison: components['schemas']['ComparisonEvent']
  row: components['schemas']['RowEvent']
  places: components['schemas']['PlacesEvent']
  done: components['schemas']['DoneEvent']
  error: components['schemas']['ErrorEvent']
}
export type AnswerHandlers = { [K in keyof AnswerEvents]?: (event: AnswerEvents[K]) => void }

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}, accept: number[] = [200]): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { Accept: 'application/json', ...(await identityHeaders()), ...init.headers },
  })
  if (!accept.includes(response.status)) {
    throw new ApiError(response.status, await errorDetail(response, path))
  }
  return (await response.json()) as T
}

async function errorDetail(response: Response, path: string): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') return body.detail
  } catch {
    // not JSON; fall through
  }
  return `${path} failed with HTTP ${response.status}`
}

/** `/readyz` answers 503 with a full report when a dependency is down; keep the report. */
export const fetchReadiness = () => request<ReadinessReport>('/readyz', {}, [200, 503])

/** This deployment's public settings; the only request that says nothing about the caller. */
export async function fetchConfig(): Promise<AppConfig> {
  const response = await fetch('/api/config', { headers: { Accept: 'application/json' } })
  if (!response.ok) throw new ApiError(response.status, 'The server is not answering.')
  return (await response.json()) as AppConfig
}

export const fetchMe = () => request<Me>('/api/me')

export const fetchMyConversations = () => request<ConversationList>('/api/conversations')

export const fetchConversation = (conversationId: string) =>
  request<ConversationDetail>(`/api/conversations/${conversationId}`)

export const fetchSnapshots = () => request<SnapshotList>('/api/snapshots')

/** A snapshot's export as the file it was, to keep in this browser. */
export async function fetchExport(datasetId: string): Promise<File> {
  const response = await fetch(`/api/snapshots/${datasetId}/export`)
  if (!response.ok) throw new ApiError(response.status, await errorDetail(response, 'The export'))
  const name = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')?.[1]
  return new File([await response.blob()], name ?? 'abb.json', { type: 'application/json' })
}

export const startRefresh = () =>
  request<RefreshJob>('/api/refresh', { method: 'POST' }, [200, 202])

export const fetchRefresh = () => request<RefreshStatus>('/api/refresh')

export const fetchSnapshot = (datasetId: string) =>
  request<SnapshotSummary>(`/api/snapshots/${datasetId}`)

/** The personal cards a snapshot describes, for the comparison pickers. */
export const fetchCards = (datasetId: string) =>
  request<CardList>(`/api/snapshots/${datasetId}/cards`)

/** Send the gzip bytes kept in local storage; the server indexes them in the background. */
export const uploadSnapshot = (gzipBytes: Uint8Array) =>
  request<SnapshotSummary>(
    '/api/snapshots',
    {
      method: 'POST',
      body: gzipBytes as BodyInit,
      headers: { 'Content-Type': 'application/json', 'Content-Encoding': 'gzip' },
    },
    [200, 202],
  )

export const searchPassages = (query: string, datasetId?: string, limit = 8) =>
  request<SearchResponse>('/api/search', {
    method: 'POST',
    body: JSON.stringify({ query, dataset_id: datasetId ?? null, limit }),
    headers: { 'Content-Type': 'application/json' },
  })

export const createConversation = (datasetId: string) =>
  request<ConversationSummary>(
    '/api/conversations',
    {
      method: 'POST',
      body: JSON.stringify({ dataset_id: datasetId }),
      headers: { 'Content-Type': 'application/json' },
    },
    [201],
  )

/**
 * Ask a question and read the answer as server-sent events, calling a handler per event.
 * Resolves when the stream ends; aborting `signal` stops it (the server records the answer
 * as interrupted). A refusal before streaming throws `ApiError` with the server's reason.
 * `compare` holds the IDs of cards to compare directly; `location` is the user's position,
 * when they shared it for this question.
 */
export async function askQuestion(
  conversationId: string,
  question: string,
  handlers: AnswerHandlers,
  signal: AbortSignal,
  extra: { compare?: string[]; location?: Location } = {},
): Promise<void> {
  const path = `/api/conversations/${conversationId}/messages`
  const response = await fetch(path, {
    method: 'POST',
    body: JSON.stringify({ question, ...extra }),
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(await identityHeaders()),
    },
    signal,
  })
  if (!response.ok || !response.body) {
    throw new ApiError(response.status, await errorDetail(response, path))
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    for (let end = buffer.indexOf('\n\n'); end >= 0; end = buffer.indexOf('\n\n')) {
      dispatch(buffer.slice(0, end), handlers)
      buffer = buffer.slice(end + 2)
    }
  }
}

function dispatch(frame: string, handlers: AnswerHandlers): void {
  let name = ''
  const data: string[] = []
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).trim())
  }
  if (!name || data.length === 0) return
  const handler = handlers[name as keyof AnswerEvents] as ((event: unknown) => void) | undefined
  handler?.(JSON.parse(data.join('\n')))
}

export const fetchPassage = (passageId: string) =>
  request<SavedPassage>(`/api/passages/${passageId}`)

export const fetchInteractions = (bucket: 'hour' | 'day', timeZone: string, days = 7) =>
  request<InteractionStats>(
    `/api/analytics/interactions?${new URLSearchParams({ bucket, tz: timeZone, days: String(days) })}`,
  )

/** Stored questions, newest first; `before` is the previous page's `next_before`. */
function fetchRecentQuestions(outcomes: Outcome[], limit: number, before: string | null) {
  const params = new URLSearchParams({ limit: String(limit) })
  if (before) params.set('before', before)
  for (const outcome of outcomes) params.append('outcome', outcome)
  return request<RecentQuestions>(`/api/messages?${params}`)
}

const LARGEST_PAGE = 100

/** The newest `count` stored questions, in as many pages as that takes. */
export async function fetchNewestQuestions(
  outcomes: Outcome[],
  count: number,
): Promise<RecentQuestions> {
  const questions: RecentQuestion[] = []
  let before: string | null = null
  do {
    const limit = Math.min(count - questions.length, LARGEST_PAGE)
    const page = await fetchRecentQuestions(outcomes, limit, before)
    questions.push(...page.questions)
    before = page.next_before ?? null
  } while (before && questions.length < count)
  return { questions, next_before: before }
}
