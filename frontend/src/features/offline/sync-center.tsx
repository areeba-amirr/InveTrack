/** Sync Center (queue, history, conflicts, cache) and Devices administration (Phase 7). */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Ban, Database, Loader2, RefreshCw, RotateCcw, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { Pagination } from '@/components/data/DataTable'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { CodeText } from '@/components/data/StatusBadge'
import { Pill } from '@/components/inventory/common'
import { CacheAge, LocalStatusBadge, RegisterDevice } from '@/components/offline/common'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useOnlineStatus } from '@/hooks/use-online-status'
import { api } from '@/lib/api/client'
import type { DeviceOut, Page, SyncOperationOut } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { clearCache, LAST_SYNC } from '@/lib/offline/cache'
import { useCacheMeta, useLive, useOffline } from '@/lib/offline/context'
import type { LocalStatus, OutboxItem } from '@/lib/offline/db'
import { CONFLICT_LABEL, LOCAL_STATUS, OP_LABEL } from '@/lib/offline/labels'
import { discard, reenter, retryNow } from '@/lib/offline/outbox'

const ORDER: LocalStatus[] = ['PENDING', 'SYNCING', 'SYNCED', 'REJECTED', 'CONFLICT', 'BLOCKED', 'FAILED']

function Stat({ label, value, tone }: { label: string; value: number | string; tone?: string }) {
  return (
    <Card className="gap-1 py-3">
      <CardContent className="px-4">
        <p className="text-xs text-muted-foreground">{label}</p>
        <p className={`text-2xl font-semibold tabular ${tone ?? ''}`}>{value}</p>
      </CardContent>
    </Card>
  )
}

export function SyncCenterPage() {
  const { can, status } = useAuth()
  const { db, device, syncing, sync, lastReport, storageError } = useOffline()
  const online = useOnlineStatus()
  const meta = useCacheMeta(db)
  const counts = useLive(async () => {
    const out = Object.fromEntries(ORDER.map((s) => [s, 0])) as Record<LocalStatus, number>
    if (!db) return out
    for (const s of ORDER) out[s] = await db.outbox.where('status').equals(s).count()
    return out
  }, [db], Object.fromEntries(ORDER.map((s) => [s, 0])) as Record<LocalStatus, number>)
  const lastSync = useLive(async () => (db ? ((await db.meta.get(LAST_SYNC))?.value as string | undefined) ?? null : null), [db], null)
  const [estimate, setEstimate] = useState<{ usage?: number; quota?: number } | null>(null)
  useEffect(() => {
    void navigator.storage?.estimate?.().then(setEstimate).catch(() => undefined)
  }, [meta])

  if (!can('offline.use')) return (<><PageHeader title="Sync Center" /><AccessDenied /></>)
  const connection = !online ? 'Offline' : status === 'offline' ? 'Server not reachable' : 'Online'
  return (
    <>
      <PageHeader
        title="Sync Center"
        description="Work recorded on this device, its synchronization with the server, and conflicts for review. The server's data always wins."
        actions={
          <Button disabled={!online || syncing || !db} onClick={() => void sync({ trigger: 'manual', manual: true })}>
            {syncing ? <Loader2 className="animate-spin" /> : <RefreshCw />} Sync now
          </Button>
        }
      />
      {storageError ? <ErrorState error={new Error(storageError)} /> : null}
      <div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <Stat label="Connection" value={connection} tone={connection === 'Online' ? 'text-success text-base' : 'text-warning-foreground dark:text-warning text-base'} />
        <Stat label="Last successful sync" value={lastSync ? formatDateTime(lastSync) ?? '—' : 'Never'} tone="text-base" />
        <Stat label="Waiting (saved on device)" value={counts.PENDING} />
        <Stat label="Synchronizing" value={counts.SYNCING} />
        <Stat label="Synchronized" value={counts.SYNCED} tone="text-success" />
        <Stat label="Rejected by server" value={counts.REJECTED} tone={counts.REJECTED ? 'text-destructive' : ''} />
        <Stat label="Needs supervisor review" value={counts.CONFLICT} tone={counts.CONFLICT ? 'text-destructive' : ''} />
        <Stat label="Blocked" value={counts.BLOCKED} />
        <Stat label="Delivery failed" value={counts.FAILED} tone={counts.FAILED ? 'text-destructive' : ''} />
        <Stat label="Last run" value={lastReport ? lastReport.outcome.replace('-', ' ') : '—'} tone="text-base capitalize" />
      </div>
      {lastReport?.message ? <p className="mb-4 text-xs text-muted-foreground">Last run: {lastReport.message}</p> : null}

      <div className="mb-4 grid gap-3 lg:grid-cols-2">
        {device ? (
          <Card className="gap-2 py-4">
            <CardHeader className="px-4"><CardTitle className="text-sm">This device</CardTitle></CardHeader>
            <CardContent className="space-y-1 px-4 text-sm">
              <p><CodeText>{device.code}</CodeText> · {device.name}</p>
              <p className="text-xs text-muted-foreground">Registered {formatDateTime(device.registeredAt)}. Offline batch codes look like <CodeText>{`{WAREHOUSE}-${device.code}-YYMMDD-0001`}</CodeText>.</p>
            </CardContent>
          </Card>
        ) : db ? <RegisterDevice /> : null}
        <CacheCard estimate={estimate} />
      </div>

      <Tabs defaultValue="queue">
        <TabsList>
          <TabsTrigger value="queue">This device</TabsTrigger>
          <TabsTrigger value="history">Server history</TabsTrigger>
          {can('sync.review') ? <TabsTrigger value="conflicts">Conflict review</TabsTrigger> : null}
          <TabsTrigger value="log">Sync log</TabsTrigger>
        </TabsList>
        <TabsContent value="queue"><Queue /></TabsContent>
        <TabsContent value="history"><ServerHistory /></TabsContent>
        {can('sync.review') ? <TabsContent value="conflicts"><ConflictReview /></TabsContent> : null}
        <TabsContent value="log"><SyncLog /></TabsContent>
      </Tabs>
    </>
  )
}

function CacheCard({ estimate }: { estimate: { usage?: number; quota?: number } | null }) {
  const { db } = useOffline()
  const meta = useCacheMeta(db)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const mb = (n?: number) => (n === undefined ? '—' : `${(n / 1_048_576).toFixed(1)} MB`)
  return (
    <Card className="gap-2 py-4">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-sm"><Database className="size-4" /> Offline data on this device</CardTitle>
        <CardDescription><CacheAge meta={meta} className="text-xs" /></CardDescription>
      </CardHeader>
      <CardContent className="px-4 text-xs">
        {meta ? (
          <div className="mb-2 grid grid-cols-2 gap-x-4 gap-y-0.5 sm:grid-cols-3">
            {Object.entries(meta.counts).map(([k, v]) => <span key={k} className="text-muted-foreground">{k.replaceAll('_', ' ')}: <span className="font-medium text-foreground tabular">{v}</span></span>)}
          </div>
        ) : null}
        <p className="text-muted-foreground">Storage used: {mb(estimate?.usage)} of {mb(estimate?.quota)} available to this site.</p>
        <Button variant="outline" size="sm" className="mt-2" disabled={!db || !meta} onClick={() => setConfirm({
          title: 'Clear the offline data cache?', confirmLabel: 'Clear cache', destructive: true,
          description: 'Downloaded products, locations, batches, stock and tasks are removed from this device. Work waiting to be synchronized is NOT removed. The cache is downloaded again on the next sync.',
          onConfirm: async () => { if (db) await clearCache(db); toast.success('Offline cache cleared') },
        })}><Trash2 /> Clear cache</Button>
      </CardContent>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </Card>
  )
}

function Queue() {
  const { db } = useOffline()
  const [filter, setFilter] = useState<LocalStatus | 'ALL'>('ALL')
  const [open, setOpen] = useState<OutboxItem | null>(null)
  const items = useLive(async () => {
    if (!db) return []
    const rows = filter === 'ALL' ? await db.outbox.toArray() : await db.outbox.where('status').equals(filter).toArray()
    return rows.sort((a, b) => b.seq - a.seq)
  }, [db, filter], [] as OutboxItem[])
  const current = open ? items.find((i) => i.id === open.id) ?? open : null
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <div className="flex flex-wrap gap-1 border-b p-2">
        {(['ALL', ...ORDER] as const).map((s) => (
          <Button key={s} size="sm" variant={filter === s ? 'secondary' : 'ghost'} onClick={() => setFilter(s)}>{s === 'ALL' ? 'All' : LOCAL_STATUS[s][0]}</Button>
        ))}
      </div>
      {items.length === 0 ? <EmptyState title="Nothing here" description="Transactions recorded on the Offline Work pages appear here until the server has decided on them." /> : (
        <div className="overflow-x-auto">
          <Table>
            <TableHeader><TableRow><TableHead>Recorded</TableHead><TableHead>Transaction</TableHead><TableHead>Status</TableHead><TableHead>Server answer / problem</TableHead></TableRow></TableHeader>
            <TableBody>
              {items.map((it) => (
                <TableRow key={it.id} className="cursor-pointer" onClick={() => setOpen(it)}>
                  <TableCell className="text-xs whitespace-nowrap">{formatDateTime(it.createdAt)}</TableCell>
                  <TableCell className="text-xs"><div className="font-medium">{OP_LABEL[it.opType]}</div><div className="text-muted-foreground">{it.label}</div></TableCell>
                  <TableCell><LocalStatusBadge status={it.status} /></TableCell>
                  <TableCell className="max-w-96 text-xs text-muted-foreground">{it.server?.conflict_type ? <span className="font-medium text-destructive">{CONFLICT_LABEL[it.server.conflict_type] ?? it.server.conflict_type}: </span> : null}{it.server?.message ?? it.lastError ?? ''}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <ItemSheet item={current} onClose={() => setOpen(null)} />
    </Card>
  )
}

function ItemSheet({ item, onClose }: { item: OutboxItem | null; onClose: () => void }) {
  const { db, sync } = useOffline()
  const online = useOnlineStatus()
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  if (!item) return null
  const act = async (fn: () => Promise<unknown>, done: string) => {
    try {
      await fn()
      toast.success(done)
    } catch (err) {
      toast.error(errorMessage(err))
      throw err
    }
  }
  const canRetry = ['FAILED', 'BLOCKED'].includes(item.status)
  const canReenter = ['REJECTED', 'CONFLICT'].includes(item.status) && item.opType !== 'dispatch.record' && !item.issuedCodes.length
  const canDiscard = ['PENDING', 'FAILED', 'BLOCKED'].includes(item.status)
  return (
    <Sheet open onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>{OP_LABEL[item.opType]}</SheetTitle>
          <SheetDescription>{item.label}</SheetDescription>
        </SheetHeader>
        <div className="space-y-3 px-4 pb-6 text-sm">
          <div className="flex items-center gap-2"><LocalStatusBadge status={item.status} /><span className="text-xs text-muted-foreground">{LOCAL_STATUS[item.status][2]}</span></div>
          {item.opType === 'dispatch.record' && item.status !== 'SYNCED' ? (
            <p className="rounded-md border border-warning/40 bg-warning/10 p-2 text-xs">This dispatch is NOT confirmed. Stock is deducted only when the server confirms it.</p>
          ) : null}
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted-foreground">Transaction id</dt><dd className="font-mono break-all">{item.id}</dd>
            <dt className="text-muted-foreground">Recorded</dt><dd>{formatDateTime(item.createdAt)} on {item.deviceCode}</dd>
            <dt className="text-muted-foreground">Attempts</dt><dd>{item.attempts}{item.nextAttemptAt ? ` · next try ${formatDateTime(new Date(item.nextAttemptAt).toISOString())}` : ''}</dd>
            {item.issuedCodes.length ? (<><dt className="text-muted-foreground">Batch codes</dt><dd className="font-mono">{item.issuedCodes.join(', ')}</dd></>) : null}
            {item.dependsOn.length ? (<><dt className="text-muted-foreground">Depends on</dt><dd className="font-mono break-all">{item.dependsOn.join(', ')}</dd></>) : null}
            {item.retryOf ? (<><dt className="text-muted-foreground">Re-entry of</dt><dd className="font-mono break-all">{item.retryOf}</dd></>) : null}
            {item.lastError ? (<><dt className="text-muted-foreground">Problem</dt><dd>{item.lastError}</dd></>) : null}
            {item.server ? (<><dt className="text-muted-foreground">Server answer</dt><dd>{item.server.status}{item.server.replayed ? ' (already processed earlier)' : ''}{item.server.conflict_type ? ` · ${CONFLICT_LABEL[item.server.conflict_type] ?? item.server.conflict_type}` : ''}{item.server.message ? ` · ${item.server.message}` : ''}</dd></>) : null}
          </dl>
          <details><summary className="cursor-pointer text-xs text-muted-foreground">Recorded data</summary><pre className="mt-1 max-h-64 overflow-auto rounded bg-muted p-2 text-[11px]">{JSON.stringify(item.payload, null, 2)}</pre></details>
          <div className="flex flex-wrap gap-2 pt-2">
            {canRetry ? <Button size="sm" disabled={!db} onClick={() => void act(async () => { await retryNow(db!, item.id); if (online) await sync({ trigger: 'retry', manual: true }) }, 'Queued for retry')}><RotateCcw /> Retry</Button> : null}
            {canReenter ? <Button size="sm" variant="outline" onClick={() => setConfirm({
              title: 'Re-enter as a new transaction?', confirmLabel: 'Re-enter',
              description: 'A new transaction with the same data is queued. The server checks it against current data again. The refused one stays on record.',
              onConfirm: () => act(() => reenter(db!, item.id), 'Re-entered as a new transaction'),
            })}><RotateCcw /> Re-enter</Button> : null}
            {canDiscard ? <Button size="sm" variant="destructive" onClick={() => setConfirm({
              title: 'Discard this transaction?', confirmLabel: 'Discard', destructive: true,
              description: 'It has NOT been accepted by the server. Discarding removes it from this device permanently; it will never be sent. Transactions depending on it will be blocked.',
              onConfirm: async () => { await act(() => discard(db!, item.id), 'Discarded'); onClose() },
            })}><Ban /> Discard</Button> : null}
          </div>
        </div>
        <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      </SheetContent>
    </Sheet>
  )
}

function ServerHistory() {
  const online = useOnlineStatus()
  const [page, setPage] = useState(1)
  const q = useQuery({ queryKey: ['/sync/history', page], queryFn: ({ signal }) => api.get<Page<SyncOperationOut>>('/sync/history', { mine: true, page, page_size: 25 }, signal), enabled: online })
  if (!online) return <EmptyState title="Needs a connection" description="The server's record of your synchronized transactions is shown when you are online." />
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-64 w-full" />
  return <OpTable data={q.data} page={page} setPage={setPage} />
}

function OpTable({ data, page, setPage, onReview }: { data: Page<SyncOperationOut>; page: number; setPage: (n: number) => void; onReview?: (op: SyncOperationOut) => void }) {
  if (!data.items.length) return <EmptyState title="No transactions" />
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <div className="overflow-x-auto">
        <Table>
          <TableHeader><TableRow><TableHead>Received</TableHead><TableHead>Transaction</TableHead><TableHead>By / device</TableHead><TableHead>Result</TableHead><TableHead>Reason</TableHead>{onReview ? <TableHead /> : null}</TableRow></TableHeader>
          <TableBody>
            {data.items.map((op) => (
              <TableRow key={op.id}>
                <TableCell className="text-xs whitespace-nowrap">{formatDateTime(op.received_at)}<div className="text-muted-foreground">recorded {formatDateTime(op.client_created_at)}</div></TableCell>
                <TableCell className="text-xs"><div className="font-medium">{OP_LABEL[op.op_type]}</div><div className="font-mono text-[11px] text-muted-foreground">{op.id.slice(0, 8)}</div></TableCell>
                <TableCell className="text-xs">{op.user?.full_name ?? '—'}<div className="text-muted-foreground">{op.device.code} · {op.device.name}</div></TableCell>
                <TableCell><Pill label={op.status === 'ACCEPTED' ? 'Accepted' : op.status === 'CONFLICT' ? (op.review_status === 'OPEN' ? 'Conflict · open' : `Conflict · ${op.review_status?.toLowerCase()}`) : op.status === 'REJECTED' ? 'Rejected' : 'Blocked'} tone={op.status === 'ACCEPTED' ? 'success' : op.status === 'BLOCKED' ? 'neutral' : op.review_status && op.review_status !== 'OPEN' ? 'neutral' : 'danger'} /></TableCell>
                <TableCell className="max-w-96 text-xs text-muted-foreground">{op.conflict_type ? <span className="font-medium text-destructive">{CONFLICT_LABEL[op.conflict_type] ?? op.conflict_type}: </span> : null}{op.message ?? ''}{op.review_notes ? <div className="mt-1 text-foreground">Review: {op.review_notes} ({op.reviewed_by?.full_name})</div> : null}</TableCell>
                {onReview ? <TableCell>{op.actions.length ? <Button size="sm" variant="outline" onClick={() => onReview(op)}>Review</Button> : null}</TableCell> : null}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <Pagination page={page} pageSize={data.page_size} total={data.total} onPage={setPage} />
    </Card>
  )
}

function ConflictReview() {
  const online = useOnlineStatus()
  const qc = useQueryClient()
  const [page, setPage] = useState(1)
  const [state, setState] = useState<'OPEN' | 'RESOLVED' | 'DISMISSED'>('OPEN')
  const [review, setReview] = useState<SyncOperationOut | null>(null)
  const [decision, setDecision] = useState<'RESOLVED' | 'DISMISSED'>('RESOLVED')
  const [notes, setNotes] = useState('')
  const q = useQuery({ queryKey: ['/sync/conflicts', state, page], queryFn: ({ signal }) => api.get<Page<SyncOperationOut>>('/sync/conflicts', { review_status: [state], page, page_size: 25 }, signal), enabled: online })
  const m = useMutation({
    mutationFn: (op: SyncOperationOut) => api.post<SyncOperationOut>(`/sync/conflicts/${op.id}/resolve`, { decision, notes: notes.trim(), version: op.version }),
    onSuccess: () => { toast.success('Review recorded'); setReview(null); void qc.invalidateQueries({ queryKey: ['/sync/conflicts'] }) },
    onError: (err) => toast.error(errorMessage(err)),
  })
  if (!online) return <EmptyState title="Needs a connection" description="Conflicts are reviewed against the server's current data." />
  return (
    <>
      <p className="mb-2 text-xs text-muted-foreground">Transactions refused because server data changed while the device was offline. Nothing was changed by them. Reviewing records your decision; it never replays the transaction. Fix the situation through the normal screens if needed.</p>
      <div className="mb-2 flex gap-1">{(['OPEN', 'RESOLVED', 'DISMISSED'] as const).map((s) => <Button key={s} size="sm" variant={state === s ? 'secondary' : 'ghost'} onClick={() => { setState(s); setPage(1) }}>{s.charAt(0) + s.slice(1).toLowerCase()}</Button>)}</div>
      {q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !q.data ? <Skeleton className="h-64 w-full" /> : <OpTable data={q.data} page={page} setPage={setPage} onReview={(op) => { setReview(op); setNotes(''); setDecision('RESOLVED') }} />}
      <Dialog open={!!review} onOpenChange={(o) => !o && setReview(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Review conflict</DialogTitle>
            <DialogDescription>{review ? `${OP_LABEL[review.op_type]} by ${review.user?.full_name ?? 'unknown'} on ${review.device.code}: ${review.message ?? ''}` : ''}</DialogDescription>
          </DialogHeader>
          <details className="text-xs"><summary className="cursor-pointer text-muted-foreground">Original data (kept unchanged)</summary><pre className="mt-1 max-h-48 overflow-auto rounded bg-muted p-2 text-[11px]">{JSON.stringify(review?.payload, null, 2)}</pre></details>
          <div className="flex gap-2">
            <Button size="sm" variant={decision === 'RESOLVED' ? 'default' : 'outline'} onClick={() => setDecision('RESOLVED')}>Resolved (handled)</Button>
            <Button size="sm" variant={decision === 'DISMISSED' ? 'default' : 'outline'} onClick={() => setDecision('DISMISSED')}>Dismiss (no action)</Button>
          </div>
          <div><Label htmlFor="review-notes">Notes (required)</Label><Textarea id="review-notes" className="mt-1" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="What was checked or done" /></div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setReview(null)}>Cancel</Button>
            <Button disabled={notes.trim().length < 3 || m.isPending} onClick={() => review && m.mutate(review)}>{m.isPending ? <Loader2 className="animate-spin" /> : null} Record decision</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function SyncLog() {
  const { db } = useOffline()
  const rows = useLive(async () => (db ? (await db.syncLog.orderBy('seq').reverse().limit(50).toArray()) : []), [db], [])
  if (!rows.length) return <EmptyState title="No synchronization runs yet" />
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <Table>
        <TableHeader><TableRow><TableHead>When</TableHead><TableHead>Trigger</TableHead><TableHead>Outcome</TableHead><TableHead className="text-right">Sent</TableHead><TableHead className="text-right">Accepted</TableHead><TableHead className="text-right">Refused</TableHead><TableHead>Message</TableHead></TableRow></TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.seq}>
              <TableCell className="text-xs whitespace-nowrap">{formatDateTime(r.at)}</TableCell>
              <TableCell className="text-xs">{r.trigger}</TableCell>
              <TableCell className="text-xs">{r.outcome}</TableCell>
              <TableCell className="text-right text-xs tabular">{r.sent}</TableCell>
              <TableCell className="text-right text-xs tabular">{r.accepted}</TableCell>
              <TableCell className="text-right text-xs tabular">{r.rejected + r.conflicts}</TableCell>
              <TableCell className="max-w-96 text-xs text-muted-foreground">{r.message}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  )
}

// ======================================================================== devices (admin)

export function DevicesPage() {
  const { can } = useAuth()
  const qc = useQueryClient()
  const [page, setPage] = useState(1)
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const q = useQuery({ queryKey: ['/devices', page], queryFn: ({ signal }) => api.get<Page<DeviceOut>>('/devices', { page, page_size: 50 }, signal), enabled: can('devices.manage') })
  if (!can('devices.manage')) return (<><PageHeader title="Devices" /><AccessDenied /></>)
  const toggle = (d: DeviceOut) => setConfirm({
    title: d.is_active ? `Deactivate ${d.code}?` : `Reactivate ${d.code}?`,
    confirmLabel: d.is_active ? 'Deactivate' : 'Reactivate',
    destructive: d.is_active,
    description: d.is_active ? 'The device can no longer synchronize. Work still queued on it stays there until it is reactivated. Its code is never reused.' : 'The device may synchronize again.',
    onConfirm: async () => {
      try {
        await api.put(`/devices/${d.id}`, { is_active: !d.is_active, version: d.version })
        toast.success('Device updated')
        void qc.invalidateQueries({ queryKey: ['/devices'] })
      } catch (err) {
        toast.error(errorMessage(err))
        throw err
      }
    },
  })
  return (
    <>
      <PageHeader title="Devices" description="Browsers registered for offline work. Device codes prefix offline batch codes and are never reused." />
      {q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !q.data ? <Skeleton className="h-64 w-full" /> : !q.data.items.length ? <EmptyState title="No devices registered yet" /> : (
        <Card className="gap-0 overflow-hidden py-0">
          <Table>
            <TableHeader><TableRow><TableHead>Code</TableHead><TableHead>Name</TableHead><TableHead>Registered by</TableHead><TableHead>Last sync</TableHead><TableHead className="text-right">Last batch no.</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
            <TableBody>
              {q.data.items.map((d) => (
                <TableRow key={d.id}>
                  <TableCell><CodeText>{d.code}</CodeText></TableCell>
                  <TableCell className="text-sm">{d.name}</TableCell>
                  <TableCell className="text-xs">{d.registered_by?.full_name ?? '—'}<div className="text-muted-foreground">{formatDateTime(d.registered_at)}</div></TableCell>
                  <TableCell className="text-xs">{d.last_sync_at ? formatDateTime(d.last_sync_at) : 'Never'}</TableCell>
                  <TableCell className="text-right text-xs tabular">{d.last_batch_seq}</TableCell>
                  <TableCell><Pill label={d.is_active ? 'Active' : 'Deactivated'} tone={d.is_active ? 'success' : 'danger'} /></TableCell>
                  <TableCell><Button size="sm" variant="outline" onClick={() => toggle(d)}>{d.is_active ? 'Deactivate' : 'Reactivate'}</Button></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Pagination page={page} pageSize={50} total={q.data.total} onPage={setPage} />
        </Card>
      )}
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
    </>
  )
}
