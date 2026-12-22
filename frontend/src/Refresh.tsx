import { useCallback, useEffect, useState } from 'react'
import { fetchRefresh, type RefreshJob, startRefresh } from './api/client'

const POLL_MS = 3000
const ACTIVE = new Set<RefreshJob['stage']>(['queued', 'crawling', 'indexing'])
const STEPS = {
  runtime: 'Reading branches, ATMs and rates',
  pages: 'Reading pages',
  documents: 'Reading linked PDFs',
} as const

/**
 * Operators only: collect the bank's site again. It runs on the server, so this page can be
 * closed; whoever opens it next sees the same refresh. `onDone` is called when one finishes.
 */
export function Refresh({ onDone }: { onDone: () => void }) {
  const [job, setJob] = useState<RefreshJob | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [watched, setWatched] = useState(false)
  const running = job !== null && ACTIVE.has(job.stage)

  const check = useCallback(() => {
    fetchRefresh()
      .then((status) => {
        setJob(status.job)
        setError(null)
      })
      .catch((reason: unknown) => setError(String(reason)))
  }, [])

  useEffect(check, [check])

  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(check, POLL_MS)
    return () => window.clearInterval(timer)
  }, [running, check])

  // Only a refresh seen running here is news; an old result is not announced again.
  if (running && !watched) setWatched(true)
  const finished = watched && job?.stage === 'ready'
  useEffect(() => {
    if (finished) onDone()
  }, [finished, onDone])

  const start = async () => {
    setError(null)
    try {
      setJob(await startRefresh())
    } catch (reason) {
      setError(String(reason))
    }
  }

  return (
    <div className="refresh">
      <button type="button" disabled={running} onClick={() => void start()}>
        {running ? 'Refreshing from ABB…' : 'Refresh from ABB'}
      </button>
      {!job && !error && (
        <p className="muted small">
          Collects the bank's site again, which takes from 25 minutes to over an hour. Chats keep working meanwhile.
        </p>
      )}
      {job && running && <Progress job={job} />}
      {job?.stage === 'ready' && job.finished_at && (
        <p className="muted small" role="status">
          Last refreshed {new Date(job.finished_at).toLocaleString()}.
        </p>
      )}
      {job?.stage === 'failed' && (
        <p className="error small" role="status">
          The last refresh failed: {job.error} The data in use has not changed.
        </p>
      )}
      {error && <p className="error small">{error}</p>}
    </div>
  )
}

function Progress({ job }: { job: RefreshJob }) {
  const what =
    job.stage === 'queued'
      ? 'Waiting for the worker'
      : job.stage === 'indexing'
        ? 'Indexing the new data'
        : STEPS[job.step ?? 'pages']
  return (
    <p className="small" role="status">
      {what}
      {job.total > 0 && `: ${job.done.toLocaleString()} of ${job.total.toLocaleString()}`}
      <progress value={job.total ? job.done : undefined} max={job.total || undefined} />
    </p>
  )
}
