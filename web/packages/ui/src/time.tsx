import { useCallback, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { TIME_STORAGE_KEY, TimeContext, readStoredTimeMode, useTime } from './timeContext.js'
import type { TimeMode } from './timeContext.js'

/**
 * Owns the viewer's choice between site time and UTC for an app (kept in
 * localStorage, like the theme) together with the site's timezone: pass
 * `timezone` when the app knows it up front, or let the page that learns it
 * call `useSiteTimezone`.
 */
export function TimeProvider({ timezone = null, children }: { timezone?: string | null; children: ReactNode }) {
  const [mode, setModeState] = useState<TimeMode>(readStoredTimeMode)
  const [pageTimezone, setTimezone] = useState<string | null>(null)

  const setMode = useCallback((next: TimeMode) => {
    setModeState(next)
    localStorage.setItem(TIME_STORAGE_KEY, next)
  }, [])

  const value = useMemo(
    () => ({ mode, setMode, timezone: pageTimezone ?? timezone, setTimezone }),
    [mode, setMode, pageTimezone, timezone],
  )
  return <TimeContext value={value}>{children}</TimeContext>
}

/**
 * A moment in the clock the viewer chose, labelled with its zone; the other
 * clock is one hover away, so both are always at hand. The one way a
 * timestamp is put on screen.
 */
export function Time({
  iso,
  date = false,
  fallback = '—',
}: {
  iso: string | Date | null | undefined
  date?: boolean
  fallback?: ReactNode
}) {
  const { format, alternate } = useTime()
  if (!iso) return <>{fallback}</>
  const machine = iso instanceof Date ? (Number.isNaN(iso.getTime()) ? undefined : iso.toISOString()) : iso
  return (
    <time dateTime={machine} title={alternate(iso, { date }) ?? undefined} className="tabular-nums">
      {format(iso, { date })}
    </time>
  )
}

/** Site time ↔ UTC. Without a known site timezone there is nothing to
 * choose between, and it only states that times are UTC. */
export function TimeToggle() {
  const { mode, setMode, timezone, zone } = useTime()
  const hasSite = Boolean(timezone) && timezone !== 'UTC'
  const showsSite = zone !== 'UTC'
  return (
    <button
      type="button"
      disabled={!hasSite}
      onClick={() => setMode(mode === 'site' ? 'utc' : 'site')}
      title={
        hasSite
          ? `Times are shown in ${showsSite ? `site time (${timezone})` : 'UTC'} — click for ${showsSite ? 'UTC' : `site time (${timezone})`}`
          : 'Times are shown in UTC'
      }
      className={[
        'flex w-full items-center justify-between gap-2 rounded-md border border-border px-3 py-1.5 text-sm font-medium text-ink transition',
        hasSite ? 'hover:border-sky hover:bg-surface-400/40' : 'cursor-default',
      ].join(' ')}
    >
      <span className="text-ink-muted">Time</span>
      <span className="truncate">{showsSite ? timezone : 'UTC'}</span>
    </button>
  )
}
