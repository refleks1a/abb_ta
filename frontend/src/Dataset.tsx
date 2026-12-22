import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  type ExportFile,
  fetchSnapshot,
  type SnapshotSummary,
  uploadSnapshot,
} from './api/client'
import {
  gzip,
  loadDataset,
  removeDataset,
  type Recovered,
  saveDataset,
  sha256,
  StorageFullError,
  type StoredDataset,
  updateMeta,
} from './storage'

type Phase =
  | { state: 'loading' }
  | { state: 'empty' }
  | { state: 'working'; step: string }
  | { state: 'stored'; dataset: Recovered }
  | { state: 'error'; message: string; dataset?: Recovered }

type ExportShape = {
  schema_version?: unknown
  source?: unknown
  generated_at?: unknown
  pages?: { language?: string; extraction?: string }[]
  service_points?: unknown[]
}

const POLL_MS = 1500

/** Read, check, compress, and keep an export; returns what is stored. */
async function prepare(file: File): Promise<{ meta: StoredDataset; gzipBytes: Uint8Array }> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let parsed: ExportShape
  try {
    parsed = JSON.parse(new TextDecoder().decode(bytes)) as ExportShape
  } catch {
    throw new Error(`${file.name} is not JSON.`)
  }
  if (parsed.schema_version !== 2 || !Array.isArray(parsed.pages)) {
    throw new Error(`${file.name} is not an ABB dataset export (schema version 2).`)
  }
  const languages: Record<string, number> = {}
  let documentCount = 0
  for (const page of parsed.pages) {
    const language = page.language ?? '?'
    languages[language] = (languages[language] ?? 0) + 1
    if (page.extraction === 'document') documentCount++
  }
  const gzipBytes = await gzip(bytes)
  const meta: StoredDataset = {
    fileName: file.name,
    fileBytes: bytes.length,
    gzipBytes: gzipBytes.length,
    storedChars: 0,
    checksum: await sha256(bytes),
    pageCount: parsed.pages.length,
    documentCount,
    servicePointCount: Array.isArray(parsed.service_points) ? parsed.service_points.length : 0,
    languages,
    generatedAt: String(parsed.generated_at ?? ''),
    storedAt: new Date().toISOString(),
  }
  return { meta, gzipBytes }
}

type Tracked = { id?: string; snapshot: SnapshotSummary | null; missing: boolean }

/** Poll a snapshot while it is indexing. State is keyed by ID, so a new ID starts clean. */
function useSnapshot(datasetId: string | undefined): Tracked {
  const [tracked, setTracked] = useState<Tracked>({ snapshot: null, missing: false })
  useEffect(() => {
    if (!datasetId) return
    let cancelled = false
    let timer: number | undefined
    const poll = async () => {
      try {
        const next = await fetchSnapshot(datasetId)
        if (cancelled) return
        setTracked({ id: datasetId, snapshot: next, missing: false })
        if (next.status === 'indexing') timer = window.setTimeout(poll, POLL_MS)
      } catch (error) {
        if (cancelled) return
        if (error instanceof ApiError && error.status === 404) {
          setTracked({ id: datasetId, snapshot: null, missing: true })
        } else {
          timer = window.setTimeout(poll, POLL_MS * 4)
        }
      }
    }
    void poll()
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [datasetId])
  return tracked.id === datasetId ? tracked : { snapshot: null, missing: false }
}

export function Dataset({
  offered,
  onReady,
}: {
  /** The current export, for a visitor who has no file. */
  offered: ExportFile | null
  onReady: (datasetId: string | null) => void
}) {
  const [phase, setPhase] = useState<Phase>({ state: 'loading' })
  const input = useRef<HTMLInputElement>(null)
  // A dataset stays in use when a later upload was refused.
  const stored = phase.state === 'stored' || phase.state === 'error' ? phase.dataset : undefined
  const { snapshot, missing } = useSnapshot(stored?.meta.datasetId)

  useEffect(() => {
    loadDataset()
      .then((dataset) => setPhase(dataset ? { state: 'stored', dataset } : { state: 'empty' }))
      .catch((error: unknown) =>
        setPhase({ state: 'error', message: `Could not read the stored dataset: ${String(error)}` }),
      )
  }, [])

  useEffect(() => {
    onReady(snapshot?.status === 'ready' ? snapshot.dataset_id : null)
  }, [snapshot, onReady])

  /** `previous` is the dataset this one replaces in the browser, if any. */
  const index = useCallback(async (dataset: Recovered, previous?: Recovered) => {
    setPhase({ state: 'working', step: 'Sending to the server for indexing…' })
    try {
      const created = await uploadSnapshot(dataset.gzip)
      const meta = { ...dataset.meta, datasetId: created.dataset_id }
      updateMeta(meta)
      setPhase({ state: 'stored', dataset: { ...dataset, meta } })
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) {
        // The server will not take this file, so it must not push out one that works.
        if (previous) saveDataset(previous.meta, previous.gzip)
        else removeDataset()
        setPhase({ state: 'error', message: errorText(error), dataset: previous })
      } else setPhase({ state: 'error', message: errorText(error), dataset })
    }
  }, [])

  const choose = useCallback(
    async (file: File, previous?: Recovered) => {
      try {
        setPhase({ state: 'working', step: `Reading and compressing ${file.name}…` })
        const { meta, gzipBytes } = await prepare(file)
        setPhase({ state: 'working', step: 'Saving to browser storage…' })
        const saved = saveDataset(meta, gzipBytes)
        await index({ meta: saved, gzip: gzipBytes, verified: true }, previous)
      } catch (error) {
        setPhase({ state: 'error', message: errorText(error) })
      }
    },
    [index],
  )

  const forget = () => {
    removeDataset()
    onReady(null)
    setPhase({ state: 'empty' })
  }

  const picker = (
    <label className="button">
      {stored ? 'Upload another export' : 'Upload dataset'}
      <input
        ref={input}
        type="file"
        accept="application/json,.json"
        hidden
        onChange={(event) => {
          const file = event.target.files?.[0]
          if (file) void choose(file, stored?.verified ? stored : undefined)
          event.target.value = ''
        }}
      />
    </label>
  )

  if (phase.state === 'loading') return <p className="muted">Checking browser storage…</p>
  if (phase.state === 'working') return <p className="muted">{phase.step}</p>
  if (phase.state === 'empty' || (phase.state === 'error' && !phase.dataset)) {
    return (
      <>
        {phase.state === 'error' && <p className="error">{phase.message}</p>}
        <p className="muted">
          Upload the JSON export written by <code>abb-scrape</code>. It is kept in this browser and
          indexed on the server.
        </p>
        <div className="actions">
          {picker}
          {offered && (
            <a className="button" href="/api/export" download={offered.name}>
              Download the current export ({mib(offered.bytes)})
            </a>
          )}
        </div>
      </>
    )
  }

  const dataset = phase.state === 'stored' ? phase.dataset : phase.dataset!
  const { meta } = dataset
  const indexFailed = snapshot?.status === 'failed'
  // Offer to send the stored copy when it is intact and the last attempt did not produce a
  // snapshot (never sent, sending failed, indexing failed, or the server lost it).
  const canIndex =
    dataset.verified && (missing || indexFailed || !meta.datasetId)
  return (
    <>
      {phase.state === 'error' && <p className="error">{phase.message}</p>}
      <dl className="facts">
        <dt>File</dt>
        <dd>
          {meta.fileName} · {mib(meta.fileBytes)} · collected {date(meta.generatedAt)}
        </dd>
        <dt>Content</dt>
        <dd>
          {meta.pageCount - meta.documentCount} pages, {meta.documentCount} documents,{' '}
          {meta.servicePointCount} branches and ATMs ·{' '}
          {Object.entries(meta.languages)
            .map(([language, count]) => `${language} ${count}`)
            .join(', ')}
        </dd>
        <dt>Browser storage</dt>
        <dd className={dataset.verified ? '' : 'error'}>
          {(meta.storedChars / 1e6).toFixed(2)} M characters (gzip {mib(meta.gzipBytes)}) ·{' '}
          {dataset.verified ? 'checksum verified' : 'checksum mismatch: upload the file again'}
        </dd>
        <dt>Index</dt>
        <dd>
          <IndexStatus snapshot={snapshot} missing={missing} hasId={Boolean(meta.datasetId)} />
        </dd>
      </dl>
      <div className="actions">
        {canIndex && (
          <button type="button" onClick={() => void index(dataset)}>
            Index again
          </button>
        )}
        {picker}
        <button type="button" className="quiet" onClick={forget}>
          Remove from browser
        </button>
      </div>
    </>
  )
}

function IndexStatus({
  snapshot,
  missing,
  hasId,
}: {
  snapshot: SnapshotSummary | null
  missing: boolean
  hasId: boolean
}) {
  if (!hasId) return <span className="muted">not indexed yet</span>
  if (missing) return <span className="error">the server no longer has this snapshot</span>
  if (!snapshot) return <span className="muted">checking…</span>
  if (snapshot.status === 'failed') return <span className="error">{snapshot.error ?? 'failed'}</span>
  if (snapshot.status === 'indexing') {
    const total = snapshot.passage_count
    const done = snapshot.embedded_count ?? 0
    return (
      <span>
        indexing… {total ? `${done.toLocaleString()} of ${total.toLocaleString()} passages` : 'splitting into passages'}
        {total > 0 && <progress value={done} max={total} />}
      </span>
    )
  }
  return (
    <span className="ok">
      ready · {snapshot.passage_count.toLocaleString()} passages · {snapshot.embedding_model}
    </span>
  )
}

function errorText(error: unknown): string {
  if (error instanceof StorageFullError || error instanceof ApiError) return error.message
  return error instanceof Error ? error.message : String(error)
}

const mib = (bytes: number) => `${(bytes / 1048576).toFixed(1)} MiB`
const date = (iso: string) => (iso ? new Date(iso).toLocaleDateString() : 'unknown')
