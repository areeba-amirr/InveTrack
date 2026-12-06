import { useSyncExternalStore } from 'react'

function subscribe(cb: () => void) {
  window.addEventListener('online', cb)
  window.addEventListener('offline', cb)
  return () => {
    window.removeEventListener('online', cb)
    window.removeEventListener('offline', cb)
  }
}

/**
 * Browser-reported connectivity. Note: `navigator.onLine === true` only means a network
 * interface is up, not that the API is reachable — the sync engine (Phase 7) will also
 * probe /api/v1/health before flushing the outbox.
 */
export function useOnlineStatus(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => navigator.onLine,
    () => true,
  )
}
