/** Network / synchronization indicators and the app-update prompt (Phase 7). */

import { CloudOff, Loader2, RefreshCw, ServerOff, Wifi, WifiOff } from 'lucide-react'
import { useEffect } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { useRegisterSW } from 'virtual:pwa-register/react'

import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useOnlineStatus } from '@/hooks/use-online-status'
import { useBackendState } from '@/lib/api/status'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { LAST_SYNC } from '@/lib/offline/cache'
import { useCacheMeta, useLive, useOffline } from '@/lib/offline/context'
import { UNSYNCED } from '@/lib/offline/db'
import { cn } from '@/lib/utils'

import { CacheAge } from './common'

function useQueueCounts() {
  const { db } = useOffline()
  return useLive(async () => {
    if (!db) return { unsynced: 0, attention: 0, lastSync: null as string | null }
    const [unsynced, attention, last] = await Promise.all([
      db.outbox.where('status').anyOf(UNSYNCED).count(),
      db.outbox.where('status').anyOf(['REJECTED', 'CONFLICT', 'FAILED']).count(),
      db.meta.get(LAST_SYNC),
    ])
    return { unsynced, attention, lastSync: (last?.value as string | undefined) ?? null }
  }, [db], { unsynced: 0, attention: 0, lastSync: null })
}

/** Header control: connectivity, queue size, last sync, "Sync now". */
export function SyncIndicator() {
  const { status, can } = useAuth()
  const { db, syncing, sync } = useOffline()
  const online = useOnlineStatus()
  const backend = useBackendState()
  const { unsynced, attention, lastSync } = useQueueCounts()
  const meta = useCacheMeta(db)
  const reachable = online && backend === 'connected' && status !== 'offline'
  if (!can('offline.use')) return null
  const Icon = syncing ? Loader2 : !online ? WifiOff : !reachable ? ServerOff : Wifi
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" className="h-8 gap-1.5 px-2" aria-label={`Synchronization: ${unsynced} waiting`}>
          <Icon className={cn('size-4', syncing && 'animate-spin', !reachable && 'text-warning-foreground dark:text-warning')} />
          {unsynced ? <span className="rounded-full bg-warning px-1.5 text-[11px] font-semibold text-warning-foreground">{unsynced}</span> : null}
          {attention ? <span className="rounded-full bg-destructive px-1.5 text-[11px] font-semibold text-white">{attention}</span> : null}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="flex flex-col gap-1 font-normal">
          <span className="text-sm font-medium">{!online ? 'Offline (no network)' : !reachable ? 'Server not reachable' : 'Online'}</span>
          <span className="text-xs text-muted-foreground">Last successful sync: {lastSync ? formatDateTime(lastSync) : 'never'}</span>
          <span className="text-xs text-muted-foreground">{unsynced} waiting · {attention} need attention</span>
          <CacheAge meta={meta} className="text-xs text-muted-foreground" />
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem disabled={!online || syncing || !db} onSelect={() => void sync({ trigger: 'manual', manual: true })}>
          <RefreshCw /> Sync now
        </DropdownMenuItem>
        <DropdownMenuItem asChild><Link to="/sync">Open Sync Center</Link></DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** Full-width notice while working without the server. */
export function OfflineBanner() {
  const { status } = useAuth()
  const online = useOnlineStatus()
  const backend = useBackendState()
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const offline = !online || status === 'offline' || backend === 'unreachable'
  if (!offline) return null
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-warning/40 bg-warning/15 px-4 py-2 text-xs">
      <CloudOff className="size-4 shrink-0" />
      <span className="font-medium">{!online ? 'You are offline.' : status === 'offline' ? 'Offline mode (server not reachable).' : 'The server is not reachable.'}</span>
      <span>Use the Offline Work pages: what you record is saved on this device and sent when you reconnect. Other pages need a connection.</span>
      {db ? <CacheAge meta={meta} className="text-xs" /> : null}
    </div>
  )
}

/** Service worker lifecycle: "ready offline" and "new version available". */
export function UpdatePrompt() {
  const {
    needRefresh: [needRefresh, setNeedRefresh],
    offlineReady: [offlineReady, setOfflineReady],
    updateServiceWorker,
  } = useRegisterSW({ immediate: true })

  useEffect(() => {
    if (!offlineReady) return
    toast.success('Ready to work offline', { description: 'The app is stored on this device and will open without a connection.' })
    setOfflineReady(false)
  }, [offlineReady, setOfflineReady])

  useEffect(() => {
    if (!needRefresh) return
    toast.info('A new version of InvTrack is available', {
      description: 'Reload to update. Work saved on this device is kept.',
      duration: Infinity,
      action: { label: 'Reload', onClick: () => void updateServiceWorker(true) },
      onDismiss: () => setNeedRefresh(false),
    })
  }, [needRefresh, setNeedRefresh, updateServiceWorker])
  return null
}
