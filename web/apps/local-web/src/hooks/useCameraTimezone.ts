import { useEffect, useState } from 'react'
import { localApiClient } from '../services/client.ts'

const POLL_INTERVAL_MS = 60_000

/** The camera's `location.timezone` (from `/api/status`), for the app-wide
 * time display. Re-read now and then so a change in Settings shows up
 * without a reload; null until known. `session` restarts it — the status is
 * not readable before signing in on a camera without a public preview. */
export function useCameraTimezone(session: unknown): string | null {
  const [timezone, setTimezone] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    const poll = () =>
      localApiClient
        .getStatus()
        .then((status) => {
          if (!cancelled) setTimezone(status.timezone)
        })
        .catch(() => undefined) // non-fatal: times read UTC until it is known
    void poll()
    const id = window.setInterval(() => void poll(), POLL_INTERVAL_MS)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [session])

  return timezone
}
