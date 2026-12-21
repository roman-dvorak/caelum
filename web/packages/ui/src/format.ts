/** Formatting shared by every view that shows a file size or a timestamp. */

const UNITS = ['B', 'kB', 'MB', 'GB', 'TB'] as const

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B'
  const exponent = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), UNITS.length - 1)
  const value = bytes / 1024 ** exponent
  // Bytes and kilobytes are never interesting to a decimal place; larger
  // units are, because that is where the retention decisions get made.
  return `${value.toFixed(exponent <= 1 ? 0 : 1)} ${UNITS[exponent]}`
}

/** The capture time in a managed file's name — `YYYYMMDD-HHMMSS[_extra]`,
 * always UTC — or null when the name does not start with one. */
export function captureTimeOf(stem: string): Date | null {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(stem)
  return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6])) : null
}

/**
 * A UTC timestamp as a clock reading in `timeZone` (an IANA name, or 'UTC'),
 * with the zone's abbreviation — "23:05:09 CEST" — so it is never a guess
 * which zone a reading is in; with `date`, the calendar date in that zone
 * too. Use it through `useTime()` / `<Time>`, which pick the zone the viewer
 * chose.
 */
export function formatInZone(iso: string | Date, timeZone: string, date = false): string {
  const when = iso instanceof Date ? iso : new Date(iso)
  if (Number.isNaN(when.getTime())) return String(iso)
  const options: Intl.DateTimeFormatOptions = {
    ...(date ? { year: 'numeric', month: '2-digit', day: '2-digit' } : {}),
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
    timeZoneName: 'short',
  }
  try {
    return new Intl.DateTimeFormat(undefined, { ...options, timeZone }).format(when)
  } catch {
    // A zone name this browser does not know: UTC, labelled as such.
    return new Intl.DateTimeFormat(undefined, { ...options, timeZone: 'UTC' }).format(when)
  }
}
