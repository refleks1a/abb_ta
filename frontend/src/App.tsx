import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { Account } from './Account'
import {
  type AppConfig,
  fetchConfig,
  fetchMe,
  fetchReadiness,
  fetchSnapshots,
  type Me,
  type ReadinessReport,
  type SnapshotList,
} from './api/client'
import { Chat } from './Chat'
import { Dataset } from './Dataset'
import { MyConversations, type Opened } from './MyConversations'
import { Search } from './Search'
import { restore, SIGNED_IN, signOut } from './session'

// The chart library is the largest dependency; load it apart from the chat.
const Insights = lazy(() => import('./Insights').then((module) => ({ default: module.Insights })))

type Load<T> = { state: 'loading' } | { state: 'ok'; data: T } | { state: 'error'; message: string }

/** Loads at once, and again whenever `version` changes, keeping what it shows meanwhile. */
function useLoad<T>(load: () => Promise<T>, version: unknown): Load<T> {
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
  }, [load, version])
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

/** Everything this page needs to know before it can ask anything as the right person. */
type Start = { config: AppConfig; me: Me }

async function begin(): Promise<Start> {
  const config = await fetchConfig()
  if (config.auth) await restore(config.auth)
  return { config, me: await fetchMe() }
}

export default function App() {
  const [start, setStart] = useState<Start | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    begin()
      .then(setStart)
      .catch((reason: unknown) => setError(String(reason)))
    // Signing in or out in another tab changes who this one is.
    const changed = (event: StorageEvent) => event.key === SIGNED_IN && window.location.reload()
    window.addEventListener('storage', changed)
    return () => window.removeEventListener('storage', changed)
  }, [])

  const refreshMe = async () => {
    const me = await fetchMe()
    setStart((current) => current && { ...current, me })
  }
  return (
    <main>
      <header>
        <h1>ABB Bank assistant</h1>
        {start?.config.auth && (
          <Account
            config={start.config.auth}
            me={start.me}
            onSignedIn={() => void refreshMe()}
            onSignOut={() => void signOut().then(refreshMe)}
          />
        )}
      </header>
      {error && <p className="error">{error}</p>}
      {start && <Page start={start} />}
      {!start && !error && <p className="muted">Loading…</p>}
    </main>
  )
}

function Page({ start: { config, me } }: { start: Start }) {
  const [readyId, setReadyId] = useState<string | null>(null)
  const [answers, setAnswers] = useState(0)
  const [resumed, setResumed] = useState<{ opened: Opened; count: number } | null>(null)
  const answered = useCallback(() => setAnswers((count) => count + 1), [])
  const chat = useRef<HTMLElement>(null)

  // Signing in keeps the chat, whose conversation moves along. Signing out clears it: the next
  // person at this browser must not read it.
  const [account, setAccount] = useState(me.user_id)
  const [people, setPeople] = useState(0)
  if (account !== me.user_id) {
    setAccount(me.user_id)
    if (account !== null) {
      setPeople(people + 1)
      setResumed(null)
    }
  }

  const goOn = (opened: Opened) => {
    setResumed({ opened, count: (resumed?.count ?? 0) + 1 })
    chat.current?.scrollIntoView({ behavior: 'smooth' })
  }
  return (
    <>
      <section>
        <h2>Dataset</h2>
        <Dataset operator={me.operator} onReady={setReadyId} />
      </section>
      <section ref={chat}>
        <h2>Ask</h2>
        <Chat
          key={`${readyId ?? 'none'} ${people} ${resumed?.count ?? 0}`}
          datasetId={readyId}
          resumed={resumed?.opened.item.dataset_id === readyId ? (resumed?.opened ?? null) : null}
          onAnswered={answered}
        />
      </section>
      <section>
        <h2>My conversations</h2>
        <MyConversations
          key={`${me.user_id ?? 'guest'} ${people}`}
          refresh={answers}
          datasetId={readyId}
          signedIn={me.user_id !== null || !config.auth}
          onContinue={goOn}
        />
      </section>
      {me.operator && <OperatorSections datasetId={readyId} answers={answers} />}
    </>
  )
}

/** Every question by everyone, and the state of the service. */
function OperatorSections({ datasetId, answers }: { datasetId: string | null; answers: number }) {
  // A dataset that became ready is a new snapshot in the list.
  const readiness = useLoad(fetchReadiness, datasetId)
  const snapshots = useLoad(fetchSnapshots, datasetId)
  return (
    <>
      <section>
        <h2>Interactions</h2>
        <Suspense fallback={<p className="muted">Loading the chart…</p>}>
          <Insights version={answers} />
        </Suspense>
      </section>
      <section>
        <h2>Search passages</h2>
        <Search datasetId={datasetId} />
      </section>
      <section>
        <h2>Snapshots</h2>
        <Snapshots result={snapshots} />
      </section>
      <section>
        <h2>Service status</h2>
        <Readiness result={readiness} />
      </section>
    </>
  )
}
