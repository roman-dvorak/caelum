/** Which clock the interface shows, and the hook that formats with it.
 * Split from time.tsx so that file exports only components (react-refresh
 * requires the split).
 *
 * Every timestamp the backend returns is UTC. The interface shows it in one
 * of exactly two clocks — UTC, or the *site's* local time (the camera's
 * `location.timezone`) — and always says which. The browser's own timezone
 * is never used: a camera is as often watched from elsewhere as from its
 * own site, and "local" has to mean the same thing to everyone looking. */

import { createContext, useContext, useEffect, useMemo } from 'react'
import { formatInZone } from './format.js'

export type TimeMode = 'site' | 'utc'

export const TIME_STORAGE_KEY = 'caelum:time'

export interface TimeContextValue {
  /** What the viewer chose; kept in this browser. */
  mode: TimeMode
  setMode: (mode: TimeMode) => void
  /** IANA name of the site's timezone; null while unknown (or for a camera
   * that does not publish it) — everything then reads UTC. */
  timezone: string | null
  /** For a page that learns the timezone itself (see `useSiteTimezone`). */
  setTimezone: (timezone: string | null) => void
}

export function readStoredTimeMode(): TimeMode {
  if (typeof localStorage === 'undefined') return 'site'
  return localStorage.getItem(TIME_STORAGE_KEY) === 'utc' ? 'utc' : 'site'
}

export const TimeContext = createContext<TimeContextValue>({
  mode: 'site',
  setMode: () => undefined,
  timezone: null,
  setTimezone: () => undefined,
})

export interface TimeFormatOptions {
  /** Include the calendar date, not just the clock. */
  date?: boolean
}

export interface TimeFormatter extends TimeContextValue {
  /** The zone times are shown in right now: the site's, or 'UTC'. */
  zone: string
  /** `iso` in the chosen clock, zone abbreviation included ("23:05:09 CEST"). */
  format: (iso: string | Date, options?: TimeFormatOptions) => string
  /** The same moment in the *other* clock — for a tooltip. Null when there
   * is no other one (site timezone unknown, or it is UTC itself). */
  alternate: (iso: string | Date, options?: TimeFormatOptions) => string | null
}

export function useTime(): TimeFormatter {
  const context = useContext(TimeContext)
  const { mode, timezone } = context
  return useMemo(() => {
    const site = timezone && timezone !== 'UTC' ? timezone : null
    const zone = mode === 'site' && site ? site : 'UTC'
    const other = zone === 'UTC' ? site : 'UTC'
    return {
      ...context,
      zone,
      format: (iso, options) => formatInZone(iso, zone, options?.date),
      alternate: (iso, options) => (other ? formatInZone(iso, other, options?.date) : null),
    }
  }, [context, mode, timezone])
}

/** Declares the timezone of the site the current page shows — for an app
 * whose pages belong to different cameras. Withdrawn again on unmount. */
export function useSiteTimezone(timezone: string | null | undefined): void {
  const { setTimezone } = useContext(TimeContext)
  useEffect(() => {
    setTimezone(timezone ?? null)
    return () => setTimezone(null)
  }, [timezone, setTimezone])
}
