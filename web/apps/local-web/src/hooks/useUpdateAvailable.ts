import { useEffect, useState } from 'react'
import { localApiClient } from '../services/client.ts'

// The backend checks for releases in the background (update.check_interval_h);
// this only reads what it found, so a slow poll is plenty.
const POLL_INTERVAL_MS = 5 * 60_000

/** The version of a newer release the backend has found, or null. Admin
 * only — the update endpoints are — so it stays idle for anyone else. */
export function useUpdateAvailable(enabled: boolean): string | null {
  const [version, setVersion] = useState<string | null>(null)

  useEffect(() => {
    if (!enabled) return
    let cancelled = false

    async function poll() {
      try {
        const status = await localApiClient.getUpdateStatus()
        if (!cancelled) setVersion(status.managed ? (status.available?.version ?? null) : null)
      } catch {
        // Not worth a dashboard error: the System page reports update problems.
      }
    }

    void poll()
    const id = window.setInterval(() => void poll(), POLL_INTERVAL_MS)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [enabled])

  return enabled ? version : null
}
