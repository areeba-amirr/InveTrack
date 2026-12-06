/** Shared UI for offline work and synchronization (Phase 7). */

import { CloudOff, HardDrive, Loader2, MonitorSmartphone, TriangleAlert } from 'lucide-react'
import { type FormEvent, type ReactNode, useState } from 'react'
import { toast } from 'sonner'

import { AccessDenied } from '@/components/data/states'
import { Pill } from '@/components/inventory/common'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useOnlineStatus } from '@/hooks/use-online-status'
import { api } from '@/lib/api/client'
import type { DeviceOut } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { isStale, type PullMeta } from '@/lib/offline/cache'
import { useOffline } from '@/lib/offline/context'
import type { LocalStatus } from '@/lib/offline/db'
import { saveDevice } from '@/lib/offline/device'
import { LOCAL_STATUS } from '@/lib/offline/labels'

export function LocalStatusBadge({ status }: { status: LocalStatus }) {
  const [label, tone, hint] = LOCAL_STATUS[status]
  return <span title={hint}><Pill label={label} tone={tone} /></span>
}

/** "As of …" note for cached data, flagged when older than 15 minutes. */
export function CacheAge({ meta, className }: { meta: PullMeta | null; className?: string }) {
  if (!meta) return <p className={className}><Pill label="No offline data yet" tone="warning" /></p>
  const stale = isStale(meta)
  return (
    <p className={className ?? 'text-xs text-muted-foreground'}>
      Offline data as of <span className="font-medium text-foreground">{formatDateTime(meta.serverTime)}</span>
      {stale ? <> · <span className="font-medium text-warning-foreground dark:text-warning">may be outdated</span></> : null}
      {meta.truncated.length ? <> · partial ({meta.truncated.join(', ')})</> : null}
    </p>
  )
}

/** Stock figures from the cache: always labelled as a possibly outdated snapshot. */
export function StaleStockNotice({ meta }: { meta: PullMeta | null }) {
  return (
    <div className="mb-3 flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-xs">
      <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warning-foreground dark:text-warning" />
      <div>
        Stock shown here is a snapshot downloaded {meta ? `at ${formatDateTime(meta.serverTime)}` : '(not downloaded yet)'} and may be outdated.
        The server checks current stock when your work is synchronized; if it no longer allows the operation, it is refused and nothing changes.
      </div>
    </div>
  )
}

/** Register this browser as an offline device (online only). */
export function RegisterDevice() {
  const { reloadDevice } = useOffline()
  const online = useOnlineStatus()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    try {
      const d = await api.post<DeviceOut>('/sync/devices', { name: name.trim() })
      await saveDevice(d)
      await reloadDevice()
      toast.success(`This device is registered as ${d.code}`)
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Card className="max-w-xl">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><MonitorSmartphone className="size-4" /> Register this device</CardTitle>
        <CardDescription>
          Offline work needs a device code issued by the server (for example D004). It prefixes batch codes created offline, so they can never collide with another device. Registration needs a connection.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <Label htmlFor="device-name">Device name</Label>
            <Input id="device-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Receiving dock tablet" minLength={2} maxLength={120} required className="mt-1" />
          </div>
          <Button type="submit" disabled={busy || !online || name.trim().length < 2}>{busy ? <Loader2 className="animate-spin" /> : null} Register</Button>
        </form>
        {!online ? <p className="mt-2 text-xs text-muted-foreground">You are offline. Connect to register.</p> : null}
      </CardContent>
    </Card>
  )
}

/** Gate for offline work pages: permission, storage and a registered device. */
export function OfflineGate({ title, description, permission, children }: { title: string; description: string; permission?: string; children: ReactNode }) {
  const { can, status } = useAuth()
  const { db, device, storageError } = useOffline()
  if (!can('offline.use') || (permission && !can(permission))) return (<><PageHeader title={title} /><AccessDenied /></>)
  return (
    <>
      <PageHeader title={title} description={description} />
      {status === 'offline' ? (
        <div className="mb-3 flex items-center gap-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-xs"><CloudOff className="size-4" /> Offline mode: what you record is saved on this device and sent when you reconnect.</div>
      ) : null}
      {storageError ? (
        <div className="mb-3 flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs"><HardDrive className="size-4" /> {storageError}</div>
      ) : !db ? null : !device ? <RegisterDevice /> : children}
    </>
  )
}
