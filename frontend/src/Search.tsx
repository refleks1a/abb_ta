import { type FormEvent, useState } from 'react'
import { type SearchResponse, searchPassages } from './api/client'

/** A plain passage search over the ready snapshot, to check retrieval before the chat. */
export function Search({ datasetId }: { datasetId: string | null }) {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<SearchResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (!datasetId) return <p className="muted">Search becomes available when a snapshot is ready.</p>

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!query.trim()) return
    setBusy(true)
    setError(null)
    try {
      setResult(await searchPassages(query.trim(), datasetId))
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <form className="search" onSubmit={(event) => void submit(event)}>
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="TamKart Classic kredit kartında komissiya nə qədərdir?"
          aria-label="Question"
        />
        <button type="submit" disabled={busy}>
          {busy ? 'Searching…' : 'Search'}
        </button>
      </form>
      {error && <p className="error">{error}</p>}
      {result && (
        <ol className="hits">
          {result.hits.map((hit) => (
            <li key={hit.passage_id}>
              <div className="hit-head">
                <a href={hit.page_url} target="_blank" rel="noreferrer">
                  {hit.page_title}
                </a>
                <span className="muted">
                  {hit.language} · {hit.passage_type} · {hit.score.toFixed(3)}
                </span>
              </div>
              {hit.heading_path.length > 0 && <div className="muted">{hit.heading_path.join(' › ')}</div>}
              <pre>{hit.text}</pre>
            </li>
          ))}
        </ol>
      )}
    </>
  )
}
