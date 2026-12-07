/**
 * Mounts the offline layer for the signed-in user and drives synchronization:
 * - when the browser comes back online,
 * - when the app is resumed (tab becomes visible),
 * - every 30 s while transactions are waiting (respecting each item's backoff),
 * - when the service worker relays a Background Sync event (browsers that support it),
 * - on demand ("Sync now").
 */

import { useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'

import { useAuth } from '@/lib/auth/auth-context'

import { OfflineContext, type OfflineContextValue } from './context'
import { getUserDb, type StoredDevice, UNSYNCED } from './db'
import { loadDevice } from './device'
import { type SyncReport, syncOnce } from './sync'
import { liveTransport } from './transport'

const TICK_MS = 30_000

/**
 * Offline work (device registration, local cache, background sync) is switched off in the
 * simplified stock system. The code is kept; set to true to re-enable it.
 */
const OFFLINE_FEATURES = false

export function OfflineProvider({ children }: { children: ReactNode }) {
  const { user, status, can } = useAuth()
  const queryClient = useQueryClient()
  const enabled = OFFLINE_FEATURES && !!user && (status === 'authenticated' || status === 'offline') && can('offline.use')
  const db = useMemo(() => (enabled && user ? getUserDb(user.id) : null), [enabled, user])
  const [device, setDevice] = useState<StoredDevice | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [lastReport, setLastReport] = useState<SyncReport | null>(null)
  const [storageError, setStorageError] = useState<string | null>(null)
  const statusRef = useRef(status)
  useEffect(() => {
    statusRef.current = status
  }, [status])

  const reloadDevice = useCallback(async () => {
    try {
      setDevice(await loadDevice())
      setStorageError(null)
    } catch (err) {
      setStorageError(err instanceof Error ? err.message : String(err))
    }
  }, [])

  useEffect(() => {
    if (!enabled) return
    let live = true
    loadDevice()
      .then((d) => live && setDevice(d))
      .catch((err: unknown) => live && setStorageError(err instanceof Error ? err.message : String(err)))
    // Ask the browser not to evict offline data under storage pressure (best effort).
    void navigator.storage?.persist?.().catch(() => false)
    return () => {
      live = false
    }
  }, [enabled])

  const sync = useCallback(async (opts: { trigger?: string; manual?: boolean } = {}) => {
    if (!db || !user) return null
    setSyncing(true)
    try {
      const report = await syncOnce(db, user.id, liveTransport, { trigger: opts.trigger ?? 'manual', manual: opts.manual })
      setLastReport(report)
      await reloadDevice()
      if (report.accepted) void queryClient.invalidateQueries()
      if (opts.manual) {
        if (report.outcome === 'synced' || report.outcome === 'nothing') {
          const refused = report.rejected + report.conflicts
          if (refused) toast.warning(`${report.accepted} synchronized, ${refused} refused by the server`, { description: 'Open the Sync Center for the reasons.' })
          else toast.success(report.sent ? `${report.accepted} transaction(s) synchronized` : 'Offline data refreshed')
        } else if (report.outcome !== 'busy') {
          toast.error('Synchronization did not complete', { description: report.message ?? report.outcome })
        }
      }
      return report
    } finally {
      setSyncing(false)
    }
  }, [db, user, queryClient, reloadDevice])

  useEffect(() => {
    if (!db) return
    const due = async (trigger: string) => {
      if (statusRef.current === 'anonymous' || !navigator.onLine) return
      if ((await db.outbox.where('status').anyOf(UNSYNCED).count()) === 0 && trigger === 'timer') return
      void sync({ trigger })
    }
    const onOnline = () => void due('online')
    const onVisible = () => document.visibilityState === 'visible' && void due('resume')
    const onMessage = (e: MessageEvent) => e.data?.type === 'invtrack-sync' && void due('background-sync')
    window.addEventListener('online', onOnline)
    document.addEventListener('visibilitychange', onVisible)
    navigator.serviceWorker?.addEventListener('message', onMessage)
    const id = window.setInterval(() => void due('timer'), TICK_MS)
    if (status === 'authenticated') void due('start') // fresh cache after sign-in
    return () => {
      window.removeEventListener('online', onOnline)
      document.removeEventListener('visibilitychange', onVisible)
      navigator.serviceWorker?.removeEventListener('message', onMessage)
      window.clearInterval(id)
    }
  }, [db, sync, status])

  const value = useMemo<OfflineContextValue>(
    () => ({ db, device, syncing, lastReport, sync, reloadDevice, storageError }),
    [db, device, syncing, lastReport, sync, reloadDevice, storageError],
  )
  return <OfflineContext.Provider value={value}>{children}</OfflineContext.Provider>
}
