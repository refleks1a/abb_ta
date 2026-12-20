import type { components } from './schema'

export type ReadinessReport = components['schemas']['ReadinessReport']
export type SnapshotList = components['schemas']['SnapshotList']
export type SnapshotSummary = components['schemas']['SnapshotSummary']

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function getJson<T>(path: string, acceptStatuses: number[] = [200]): Promise<T> {
  const response = await fetch(path, { headers: { Accept: 'application/json' } })
  if (!acceptStatuses.includes(response.status)) {
    throw new ApiError(response.status, `GET ${path} failed with HTTP ${response.status}`)
  }
  return (await response.json()) as T
}

/** `/readyz` answers 503 with a full report when a dependency is down; keep the report. */
export const fetchReadiness = () => getJson<ReadinessReport>('/readyz', [200, 503])

export const fetchSnapshots = () => getJson<SnapshotList>('/api/snapshots')
