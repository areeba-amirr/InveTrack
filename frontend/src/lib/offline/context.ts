import { liveQuery } from 'dexie'
import { createContext, type DependencyList, useContext, useEffect, useState } from 'react'

import { pullMeta } from './cache'
import type { StoredDevice, UserDb } from './db'
import type { SyncReport } from './sync'

export interface OfflineContextValue {
  /** This user's local database, or null when offline work is not available to them. */
  db: UserDb | null
  device: StoredDevice | null
  /** True while a synchronization is running in this tab. */
  syncing: boolean
  lastReport: SyncReport | null
  sync: (opts?: { trigger?: string; manual?: boolean }) => Promise<SyncReport | null>
  reloadDevice: () => Promise<void>
  storageError: string | null
}

export const OfflineContext = createContext<OfflineContextValue | null>(null)

export function useOffline(): OfflineContextValue {
  const ctx = useContext(OfflineContext)
  if (!ctx) throw new Error('useOffline must be used inside OfflineProvider')
  return ctx
}

/** Subscribe to an IndexedDB query; re-runs whenever the tables it reads change. */
export function useLive<T>(query: () => Promise<T>, deps: DependencyList, initial: T): T {
  const [value, setValue] = useState<T>(initial)
  // The caller lists the query's inputs in `deps`, as with useMemo.
  /* oxlint-disable react-hooks/exhaustive-deps */
  useEffect(() => {
    const sub = liveQuery(query).subscribe({ next: setValue, error: () => setValue(initial) })
    return () => sub.unsubscribe()
  }, deps)
  /* oxlint-enable react-hooks/exhaustive-deps */
  return value
}

/** Metadata of the last download of offline data (time, counts, truncation). */
export function useCacheMeta(db: UserDb | null) {
  return useLive(async () => (db ? pullMeta(db) : null), [db], null)
}
