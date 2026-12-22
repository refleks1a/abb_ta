import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Rectangle,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { fetchInteractions, type InteractionStats } from './api/client'
import { OUTCOMES } from './outcomes'
import { RecentQuestions } from './RecentQuestions'

type Bucket = 'hour' | 'day'

/** Each view is a window and its bucket: the last day per hour, or the last week per day. */
const VIEWS = {
  hour: { days: 1, button: 'Last 24 hours', window: 'last 24 hours', column: 'Hour' },
  day: { days: 7, button: 'Last 7 days', window: 'last 7 days', column: 'Day' },
} as const

/** While an answer is still being written or recorded, read the numbers again shortly. */
const RECHECK_MS = 1500
const RECHECKS = 20

/** Drawn outcomes in stack order (bottom first), which is also their color-slot order. */
const SERIES = (['answered', 'not_found', 'stopped', 'failed', 'declined', 'clarified'] as const).map((key) => ({
  key,
  label: OUTCOMES[key].label,
  color: OUTCOMES[key].color ?? undefined,
}))
type SeriesKey = (typeof SERIES)[number]['key']
type Row = Record<SeriesKey, number> & {
  tick: string
  /** Questions still being answered: counted in the total, not drawn. */
  inProgress: number
  label: string
  total: number
  top: SeriesKey | null
}

const TIME_ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone

/**
 * Questions over time by outcome, from the stored messages. `version` changes after each
 * answer, which reloads the numbers.
 */
export function Insights({ version }: { version: number }) {
  const [bucket, setBucket] = useState<Bucket>('hour')
  const [result, setResult] = useState<{ stats?: InteractionStats; error?: string }>({})
  const [recheck, setRecheck] = useState(0)
  const rechecks = useRef(0)
  const view = VIEWS[bucket]

  useEffect(() => {
    rechecks.current = 0
  }, [bucket, version])

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    fetchInteractions(bucket, TIME_ZONE, VIEWS[bucket].days)
      .then((stats) => {
        if (cancelled) return
        setResult({ stats })
        // A stopped answer is recorded a moment after the browser lets go of it.
        if (stats.totals.in_progress > 0 && rechecks.current < RECHECKS) {
          rechecks.current += 1
          timer = setTimeout(() => setRecheck((count) => count + 1), RECHECK_MS)
        }
      })
      .catch((error: unknown) => !cancelled && setResult({ error: String(error) }))
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [bucket, version, recheck])

  const rows = useMemo(() => (result.stats ? toRows(result.stats) : []), [result.stats])

  if (result.error) return <p className="error">{result.error}</p>
  if (!result.stats) return <p className="muted">Loading interactions…</p>
  const { totals } = result.stats
  const answered = answeredCount(totals)
  return (
    <div className="insights">
      <dl className="tiles">
        <Tile label={`Questions, ${view.window}`} value={totals.total.toLocaleString()} />
        <Tile label="Answered with a source" value={percent(answered, totals.total)} />
        <Tile label="Not found in the data" value={percent(totals.not_found, totals.total)} />
        <Tile
          label="Median time to first words"
          value={
            totals.median_first_text_ms == null
              ? '–'
              : `${(totals.median_first_text_ms / 1000).toFixed(1)} s`
          }
        />
      </dl>

      <div className="chart-controls">
        <div role="group" aria-label="Group by" className="segmented">
          {(['hour', 'day'] as const).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={bucket === value}
              onClick={() => setBucket(value)}
            >
              {VIEWS[value].button}
            </button>
          ))}
        </div>
        <ul className="legend">
          {SERIES.map((series) => (
            <li key={series.key}>
              <span className="swatch" style={{ background: series.color }} aria-hidden />
              {series.label}
            </li>
          ))}
        </ul>
      </div>

      {totals.total === 0 ? (
        <p className="muted">
          No questions in the {view.window}. Ask one above and it appears here.
        </p>
      ) : (
        <>
          <div
            className="chart"
            role="img"
            aria-label={`Questions per ${bucket} in the ${view.window}, by outcome; the table below lists the numbers`}
          >
            <ResponsiveContainer width="100%" height={220}>
              <BarChart
                data={rows}
                barCategoryGap="20%"
                margin={{ top: 8, right: 8, bottom: 0, left: -16 }}
              >
                <CartesianGrid vertical={false} stroke="var(--grid)" />
                <XAxis
                  dataKey="tick"
                  tickLine={false}
                  axisLine={{ stroke: 'var(--axis)' }}
                  tick={{ fill: 'var(--muted)', fontSize: 12 }}
                  minTickGap={16}
                />
                <YAxis
                  allowDecimals={false}
                  tickLine={false}
                  axisLine={false}
                  tick={{ fill: 'var(--muted)', fontSize: 12 }}
                />
                <Tooltip
                  content={<ChartTip />}
                  cursor={{ fill: 'var(--hover)' }}
                  isAnimationActive={false}
                />
                {SERIES.map((series) => (
                  <Bar
                    key={series.key}
                    dataKey={series.key}
                    name={series.label}
                    stackId="outcomes"
                    fill={series.color}
                    maxBarSize={24}
                    isAnimationActive={false}
                    shape={(props: unknown) => (
                      <Segment {...(props as SegmentProps)} seriesKey={series.key} />
                    )}
                  />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>

          <details className="table-view">
            <summary>Show as a table</summary>
            <table>
              <thead>
                <tr>
                  <th scope="col">{view.column}</th>
                  {SERIES.map((series) => (
                    <th scope="col" key={series.key}>
                      {series.label}
                    </th>
                  ))}
                  <th scope="col">In progress</th>
                  <th scope="col">Total</th>
                </tr>
              </thead>
              <tbody>
                {rows
                  .filter((row) => row.total > 0)
                  .map((row) => (
                    <tr key={row.label}>
                      <th scope="row">{row.label}</th>
                      {SERIES.map((series) => (
                        <td key={series.key}>{row[series.key]}</td>
                      ))}
                      <td>{row.inProgress}</td>
                      <td>{row.total}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
            <p className="muted">Periods without questions are left out of the table.</p>
          </details>
        </>
      )}

      {/* Both counters only grow, so their sum changes whenever either does. */}
      <RecentQuestions refresh={version + recheck} />
    </div>
  )
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="tile">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  )
}

type SegmentProps = {
  x?: number
  y?: number
  width?: number
  height?: number
  fill?: string
  payload?: Row
  seriesKey: SeriesKey
}

/** A stacked segment: 2px of air above each lower segment, 4px rounded top on the topmost. */
function Segment({ x = 0, y = 0, width = 0, height = 0, fill, payload, seriesKey }: SegmentProps) {
  if (height <= 0) return null
  const top = payload?.top === seriesKey
  const gap = top ? 0 : Math.min(2, height / 2)
  return (
    <Rectangle
      x={x}
      y={y + gap}
      width={width}
      height={height - gap}
      fill={fill}
      radius={top ? [4, 4, 0, 0] : 0}
    />
  )
}

type TipProps = {
  active?: boolean
  payload?: { payload: Row }[]
}

function ChartTip({ active, payload }: TipProps) {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="chart-tip">
      <strong>{row.label}</strong>
      <ul>
        {SERIES.filter((series) => row[series.key] > 0).map((series) => (
          <li key={series.key}>
            <span className="swatch" style={{ background: series.color }} aria-hidden />
            {series.label}
            <span className="value">{row[series.key]}</span>
          </li>
        ))}
      </ul>
      <span className="muted">
        {row.total} questions
        {row.inProgress > 0 && `, ${row.inProgress} still being answered`}
      </span>
    </div>
  )
}

const DAY = new Intl.DateTimeFormat(undefined, {
  timeZone: TIME_ZONE,
  month: 'short',
  day: 'numeric',
})
const HOUR = new Intl.DateTimeFormat(undefined, {
  timeZone: TIME_ZONE,
  hour: '2-digit',
  minute: '2-digit',
})
const DAY_HOUR = new Intl.DateTimeFormat(undefined, {
  timeZone: TIME_ZONE,
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

/** Chart rows: a short axis tick, and a full label for the tooltip and the table. */
function toRows(stats: InteractionStats): Row[] {
  const tick = stats.bucket === 'day' ? DAY : HOUR
  const label = stats.bucket === 'day' ? DAY : DAY_HOUR
  return stats.buckets.map((bucket) => {
    const values: Record<SeriesKey, number> = {
      answered: answeredCount(bucket),
      not_found: bucket.not_found,
      stopped: bucket.interrupted,
      failed: bucket.failed,
      declined: bucket.declined,
      clarified: bucket.clarified,
    }
    const top = [...SERIES].reverse().find((series) => values[series.key] > 0)?.key ?? null
    const start = new Date(bucket.start)
    return {
      ...values,
      tick: tick.format(start),
      inProgress: bucket.in_progress,
      label: label.format(start),
      total: bucket.total,
      top,
    }
  })
}

/** Completed replies that are none of the other completed outcomes. */
function answeredCount(counts: InteractionStats['totals']): number {
  return counts.completed - counts.not_found - counts.declined - counts.clarified
}

function percent(part: number, whole: number): string {
  return whole ? `${Math.round((100 * part) / whole)}%` : '–'
}
