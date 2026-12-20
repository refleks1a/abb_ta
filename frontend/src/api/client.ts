import type { components } from './schema'

export type ReadinessReport = components['schemas']['ReadinessReport']
export type SnapshotList = components['schemas']['SnapshotList']
export type SnapshotSummary = components['schemas']['SnapshotSummary']
export type SearchResponse = components['schemas']['SearchResponse']
export type SearchHit = components['schemas']['SearchHit']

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
    headers: { Accept: 'application/json', ...init.headers },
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

export const fetchSnapshots = () => request<SnapshotList>('/api/snapshots')

export const fetchSnapshot = (datasetId: string) =>
  request<SnapshotSummary>(`/api/snapshots/${datasetId}`)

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
