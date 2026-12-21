import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import {
  fetchReadiness,
  fetchSnapshots,
  type ReadinessReport,
  type SnapshotList,
} from './api/client'
import { Chat } from './Chat'
import { Dataset } from './Dataset'
import { Search } from './Search'

// The chart library is the largest dependency; load it apart from the chat.
const Insights = lazy(() => import('./Insights').then((module) => ({ default: module.Insights })))

type Load<T> = { state: 'loading' } | { state: 'ok'; data: T } | { state: 'error'; message: string }

function useLoad<T>(load: () => Promise<T>): Load<T> {
  const [result, setResult] = useState<Load<T>>({ state: 'loading' })
  useEffect(() => {
    let cancelled = false
    load()
      .then((data) => !cancelled && setResult({ state: 'ok', data }))
      .catch((error: unknown) => {
        if (!cancelled) setResult({ state: 'error', message: String(error) })
      })
    return () => {
      cancelled = true
    }
  }, [load])
  return result
}

function Readiness({ result }: { result: Load<ReadinessReport> }) {
  if (result.state === 'loading') return <p className="muted">Checking services…</p>
  if (result.state === 'error') return <p className="error">{result.message}</p>
  const report = result.data
  return (
    <>
      <p className={report.ready ? 'ok' : 'error'}>
        {report.ready ? 'All services ready' : 'Not ready'} · api {report.version}
      </p>
      <ul className="checks">
        {report.checks.map((check) => (
          <li key={check.name}>
            <span className={check.status === 'ok' ? 'dot ok' : 'dot error'} aria-hidden />
            <strong>{check.name}</strong>
            <span className="muted">{check.detail ?? check.status}</span>
            <span className="muted">{check.latency_ms} ms</span>
          </li>
        ))}
      </ul>
    </>
  )
}

function Snapshots({ result }: { result: Load<SnapshotList> }) {
  if (result.state === 'loading') return <p className="muted">Loading snapshots…</p>
  if (result.state === 'error') return <p className="error">{result.message}</p>
  if (result.data.snapshots.length === 0) {
    return <p className="muted">No dataset yet. Upload an ABB export to build the first snapshot.</p>
  }
  return (
    <ul className="checks">
      {result.data.snapshots.map((snapshot) => (
        <li key={snapshot.dataset_id}>
          <strong>{snapshot.status}</strong>
          <span>{snapshot.passage_count} passages</span>
          <span className="muted">
            {snapshot.collected_at ? new Date(snapshot.collected_at).toLocaleString() : 'not collected'}
          </span>
        </li>
      ))}
    </ul>
  )
}

export default function App() {
  const readiness = useLoad(fetchReadiness)
  const snapshots = useLoad(fetchSnapshots)
  const [readyId, setReadyId] = useState<string | null>(null)
  const [answers, setAnswers] = useState(0)
  const answered = useCallback(() => setAnswers((count) => count + 1), [])
  return (
    <main>
      <h1>ABB Bank assistant</h1>
      <section>
        <h2>Dataset</h2>
        <Dataset onReady={setReadyId} />
      </section>
      <section>
        <h2>Ask</h2>
        <Chat key={readyId ?? 'none'} datasetId={readyId} onAnswered={answered} />
      </section>
      <section>
        <h2>Interactions</h2>
        <Suspense fallback={<p className="muted">Loading the chart…</p>}>
          <Insights version={answers} />
        </Suspense>
      </section>
      <section>
        <h2>Search passages</h2>
        <Search datasetId={readyId} />
      </section>
      <section>
        <h2>Snapshots</h2>
        <Snapshots result={snapshots} />
      </section>
      <section>
        <h2>Service status</h2>
        <Readiness result={readiness} />
      </section>
    </main>
  )
}
