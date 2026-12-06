import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, Ban, CheckCheck, CheckCircle2, Loader2, MapPin, Play, ScanBarcode, UserPlus, XCircle } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Banner, Meta, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { SalesStatusBadge, UnitCell } from '@/components/sales/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useList, useWrite } from '@/lib/api/hooks'
import type { ExceptionType, PickException, PickingTask, PickLine, Resolution, ScanResult, TaskStatus } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { isKg, toGrams } from '@/lib/qty'
import { EXCEPTION_LABEL, ORDER_INVALIDATE, RESOLUTION_HELP, RESOLUTION_LABEL } from '@/lib/sales'
import { ALL, opt, useDocActions } from '@/lib/stockops'
import { cn } from '@/lib/utils'

const OPEN_TASK: TaskStatus[] = ['PENDING', 'ASSIGNED', 'IN_PROGRESS', 'EXCEPTION']
const DONE_LINE = ['PICKED', 'SHORT', 'CANCELLED']

const toPick = (l: PickLine) => ({ crates: l.to_pick_crates, kg: l.to_pick_kg })
const picked = (l: PickLine) => ({ crates: l.batch.tracks_crates ? l.picked_crates : null, kg: l.batch.tracks_kg ? l.picked_kg : null })

// ------------------------------------------------------------------ dashboard

export function PickingDashboardPage() {
  const { can, user } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('OPEN')
  const [wh, setWh] = useState(ALL)
  const [mine, setMine] = useState(false)
  const [page, setPage] = useState(1)
  const list = useList<PickingTask>('/picking-tasks', {
    q, status: status === 'OPEN' ? OPEN_TASK : status === ALL ? undefined : [status], warehouse_id: opt(wh), mine, page, page_size: 25,
  }, can('picking.read'))
  if (!can('picking.read')) return (<><PageHeader title="Picking" /><AccessDenied /></>)
  const cols: Column<PickingTask>[] = [
    { key: 'no', header: 'Task', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.picking_number}</div><div className="text-xs text-muted-foreground">{r.order_number}</div></div> },
    { key: 'cust', header: 'Customer', cell: (r) => <div><div>{r.customer.name}</div><div className="text-xs text-muted-foreground">{r.warehouse.code}</div></div>, hideBelow: 'md' },
    { key: 'who', header: 'Picker', cell: (r) => r.assigned_to ? <span className={cn('text-sm', r.assigned_to.id === user?.id && 'font-medium text-primary')}>{r.assigned_to.full_name}</span> : <span className="text-xs text-muted-foreground">Unassigned</span> },
    { key: 'prog', header: 'Progress', cell: (r) => <div className="tabular text-xs"><div>{r.lines_done} / {r.line_count} lines</div>{r.open_exceptions ? <div className="text-destructive">{r.open_exceptions} open exception(s)</div> : null}</div> },
    { key: 'status', header: 'Status', cell: (r) => <SalesStatusBadge status={r.status} /> },
    { key: 'at', header: 'Created', cell: (r) => <span className="tabular text-xs">{formatDateTime(r.created_at)}</span>, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Picking" description="Picking lists generated from reservations, in bin order. Picking does not move stock: it leaves the warehouse only when a dispatch is confirmed."
        actions={can('picking.read') ? <Button variant="outline" asChild><Link to="/picking/exceptions"><AlertTriangle /> Exceptions</Link></Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar end={<label className="flex items-center gap-2 text-sm"><Checkbox checked={mine} onCheckedChange={(v) => { setMine(v === true); setPage(1) }} /> Assigned to me</label>}>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Task or order number" />
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-44" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="OPEN">Open</SelectItem><SelectItem value={ALL}>All</SelectItem>
              {(['PENDING', 'ASSIGNED', 'IN_PROGRESS', 'EXCEPTION', 'PICKED', 'PARTIALLY_PICKED', 'CANCELLED'] as const).map((s) => <SelectItem key={s} value={s}>{s.replaceAll('_', ' ').toLowerCase()}</SelectItem>)}
            </SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/picking/${r.id}`)} empty={{ title: 'No picking tasks', description: 'Create one from a reserved sales order.' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

// ------------------------------------------------------------------ dialogs

function AssignDialog({ task, open, onClose }: { task: PickingTask; open: boolean; onClose: () => void }) {
  const pickers = useQuery({ queryKey: ['/picking-tasks', task.id, 'pickers'], queryFn: ({ signal }) => api.get<{ id: string; full_name: string; email: string }[]>(`/picking-tasks/${task.id}/pickers`, undefined, signal), enabled: open })
  const [userId, setUserId] = useState(task.assigned_to?.id ?? '')
  const [err, setErr] = useState<string | null>(null)
  const assign = useWrite<void, PickingTask>((_, key) => api.post(`/picking-tasks/${task.id}/assign`, { user_id: userId }, key), ORDER_INVALIDATE)
  return (
    <Dialog open={open} onOpenChange={(o) => !o && !assign.isPending && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>Assign {task.picking_number}</DialogTitle><DialogDescription>Only users who may pick in {task.warehouse.code} are listed.</DialogDescription></DialogHeader>
        <Select value={userId} onValueChange={setUserId}>
          <SelectTrigger aria-label="Picker"><SelectValue placeholder={pickers.isFetching ? 'Loading…' : 'Choose picker'} /></SelectTrigger>
          <SelectContent>{(pickers.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.full_name} · {p.email}</SelectItem>)}</SelectContent>
        </Select>
        {err ? <p className="text-sm text-destructive" role="alert">{err}</p> : null}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={assign.isPending}>Cancel</Button>
          <Button disabled={!userId || assign.isPending} onClick={() => void assign.mutateAsync().then(() => { toast.success('Picker assigned'); onClose() }).catch((e: unknown) => setErr(errorMessage(e)))}>{assign.isPending ? <Loader2 className="animate-spin" /> : null} Assign</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ExceptionDialog({ task, line, open, onClose, scanned }: { task: PickingTask; line: PickLine | null; open: boolean; onClose: () => void; scanned?: string }) {
  const [type, setType] = useState<ExceptionType>(scanned ? 'WRONG_BATCH' : 'SHORTAGE')
  const [crates, setCrates] = useState('')
  const [kg, setKg] = useState('')
  const [notes, setNotes] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const report = useWrite<void, PickingTask>((_, key) => api.post(`/picking-tasks/${task.id}/lines/${line!.id}/exceptions`, {
    exception_type: type, crates: crates.trim() === '' ? null : Number(crates), kg: kg.trim() === '' ? null : kg.trim(), scanned_code: scanned || null, notes,
  }, key), ORDER_INVALIDATE)
  const submit = async () => {
    if (notes.trim().length < 3) return setErr('Describe what you found (at least 3 characters).')
    if (crates.trim() && !/^\d+$/.test(crates.trim())) return setErr('Crates must be a whole number.')
    if (kg.trim() && (!isKg(kg) || kg.trim().startsWith('-'))) return setErr('Kg: up to 3 decimals, 0 or more.')
    try {
      await report.mutateAsync()
      toast.success('Exception reported; a supervisor will review it')
      onClose()
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !o && !report.isPending && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>Report a picking exception</DialogTitle><DialogDescription>{line ? `Line ${line.sequence}: ${line.batch.batch_code} at ${line.location.full_code}. ` : ''}Nothing changes in stock or reservations until a supervisor resolves it.</DialogDescription></DialogHeader>
        <div className="flex flex-col gap-3">
          <Select value={type} onValueChange={(v) => setType(v as ExceptionType)}>
            <SelectTrigger aria-label="Exception type"><SelectValue /></SelectTrigger>
            <SelectContent>{Object.entries(EXCEPTION_LABEL).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
          </Select>
          <div className="grid grid-cols-2 gap-2">
            <div className="flex flex-col gap-1"><Label htmlFor="ec">Crates affected</Label><Input id="ec" inputMode="numeric" value={crates} onChange={(e) => setCrates(e.target.value)} /></div>
            <div className="flex flex-col gap-1"><Label htmlFor="ek">Kg affected</Label><Input id="ek" inputMode="decimal" value={kg} onChange={(e) => setKg(e.target.value)} /></div>
          </div>
          {scanned ? <p className="text-xs text-muted-foreground">Scanned code recorded: <span className="font-mono">{scanned}</span></p> : null}
          <div className="flex flex-col gap-1"><Label htmlFor="en">What happened</Label><Textarea id="en" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="e.g. Only 4 crates in the bin; 1 crate crushed" /></div>
          {err ? <p className="text-sm text-destructive" role="alert">{err}</p> : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={report.isPending}>Cancel</Button>
          <Button variant="destructive" onClick={() => void submit()} disabled={report.isPending}>{report.isPending ? <Loader2 className="animate-spin" /> : null} Report</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ResolveDialog({ exc, onClose }: { exc: PickException | null; onClose: () => void }) {
  const [resolution, setResolution] = useState<Resolution>('RELEASE_SHORTFALL')
  const [notes, setNotes] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const resolve = useWrite<void, PickException>((_, key) => api.post(`/picking-exceptions/${exc!.id}/resolve`, { resolution, notes }, key), ORDER_INVALIDATE)
  return (
    <Dialog open={exc !== null} onOpenChange={(o) => !o && !resolve.isPending && onClose()}>
      <DialogContent>
        <DialogHeader><DialogTitle>Resolve exception</DialogTitle><DialogDescription>{exc ? `${EXCEPTION_LABEL[exc.exception_type]} on ${exc.batch_code} at ${exc.location.full_code}: “${exc.notes}”` : ''}</DialogDescription></DialogHeader>
        <div className="flex flex-col gap-3">
          <Select value={resolution} onValueChange={(v) => setResolution(v as Resolution)}>
            <SelectTrigger aria-label="Resolution"><SelectValue /></SelectTrigger>
            <SelectContent>{Object.entries(RESOLUTION_LABEL).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">{RESOLUTION_HELP[resolution]}</p>
          <div className="flex flex-col gap-1"><Label htmlFor="rn">Supervisor notes</Label><Textarea id="rn" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
          {err ? <p className="text-sm text-destructive" role="alert">{err}</p> : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={resolve.isPending}>Cancel</Button>
          <Button disabled={resolve.isPending} onClick={() => { if (notes.trim().length < 3) { setErr('Notes are required (at least 3 characters).'); return } void resolve.mutateAsync().then(() => { toast.success('Exception resolved'); onClose() }).catch((e: unknown) => setErr(errorMessage(e))) }}>{resolve.isPending ? <Loader2 className="animate-spin" /> : null} Resolve</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function ExceptionList({ rows, onResolve, showTask = false }: { rows: PickException[]; onResolve: (e: PickException) => void; showTask?: boolean }) {
  return (
    <Table>
      <TableHeader><TableRow className="hover:bg-transparent">{showTask ? <TableHead>Task · order</TableHead> : null}<TableHead>Type</TableHead><TableHead>Batch · bin</TableHead><TableHead>Affected</TableHead><TableHead>Notes</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
      <TableBody>
        {rows.map((x) => (
          <TableRow key={x.id} className="align-top">
            {showTask ? <TableCell><Link className="font-mono text-[13px] text-primary hover:underline" to={`/picking/${x.task_id}`}>{x.picking_number}</Link><div className="font-mono text-xs text-muted-foreground">{x.order_number}</div></TableCell> : null}
            <TableCell className="text-sm font-medium">{EXCEPTION_LABEL[x.exception_type]}</TableCell>
            <TableCell><span className="font-mono text-[13px]">{x.batch_code}</span><div className="font-mono text-xs text-muted-foreground">{x.location.full_code}</div>{x.scanned_code ? <div className="text-xs text-destructive">scanned {x.scanned_code}</div> : null}</TableCell>
            <TableCell><UnitCell q={{ crates: x.crates, kg: x.kg }} /></TableCell>
            <TableCell className="max-w-xs text-xs"><div>{x.notes}</div><div className="text-muted-foreground">{x.reported_by?.full_name} · {formatDateTime(x.reported_at)}</div>{x.resolution ? <div className="mt-1"><strong>{RESOLUTION_LABEL[x.resolution]}</strong> by {x.resolved_by?.full_name}: {x.resolution_notes}</div> : null}</TableCell>
            <TableCell><SalesStatusBadge status={x.status} /></TableCell>
            <TableCell>{x.actions.includes('resolve') ? <Button size="sm" onClick={() => onResolve(x)}>Resolve</Button> : null}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

// ------------------------------------------------------------------ task details

export function PickingTaskPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/picking-tasks', id], queryFn: ({ signal }) => api.get<PickingTask>(`/picking-tasks/${id}`, undefined, signal) })
  const act = useDocActions<PickingTask>(`/picking-tasks/${id}`, ORDER_INVALIDATE)
  const [assigning, setAssigning] = useState(false)
  const [excLine, setExcLine] = useState<PickLine | null>(null)
  const [resolving, setResolving] = useState<PickException | null>(null)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const t = q.data
  const can = (a: string) => t.actions.includes(a)
  return (
    <>
      <PageHeader title={t.picking_number} description={`${t.order_number} · ${t.customer.name} · ${t.warehouse.code}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('assign') ? <Button variant="outline" onClick={() => setAssigning(true)}><UserPlus /> {t.assigned_to ? 'Reassign' : 'Assign picker'}</Button> : null}
            {can('start') ? <Button onClick={() => act.ask('start', `Start ${t.picking_number}?`, 'You will scan each batch label and record what you actually pick.', 'Start picking', 'Picking started')}><Play /> Start</Button> : null}
            {can('scan') ? <Button asChild><Link to={`/picking/${t.id}/scan`}><ScanBarcode /> Scan &amp; pick</Link></Button> : null}
            {can('complete') ? <Button variant="outline" onClick={() => act.ask('complete', `Complete ${t.picking_number}?`, 'Every line must be fully picked or have a resolved exception. Picked stock can then be dispatched.', 'Complete', 'Picking completed')}><CheckCheck /> Complete</Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${t.picking_number}?`, 'Reservations stay in place; a new task can be created.', 'Cancel task', 'Task cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {t.open_exceptions ? <Banner tone="danger">{t.open_exceptions} open exception(s) are waiting for a supervisor. The task cannot be completed until they are resolved.</Banner> : null}
      {t.status === 'CANCELLED' ? <Banner tone="danger">Cancelled: {t.cancel_reason}</Banner> : null}
      <Card className="mb-4">
        <CardContent>
          <dl className="grid grid-cols-2 gap-4 md:grid-cols-5">
            <Meta label="Status"><SalesStatusBadge status={t.status} /></Meta>
            <Meta label="Order"><Link className="font-mono text-primary hover:underline" to={`/sales-orders/${t.order_id}`}>{t.order_number}</Link></Meta>
            <Meta label="Picker">{t.assigned_to?.full_name ?? 'Unassigned'}</Meta>
            <Meta label="Progress">{t.lines_done} / {t.line_count} lines</Meta>
            <Meta label="Completed">{t.completed_at ? `${formatDateTime(t.completed_at)} · ${t.completed_by?.full_name}` : '—'}</Meta>
          </dl>
        </CardContent>
      </Card>
      <Card className="mb-4 gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Pick list (walk in this order)</CardTitle></CardHeader>
        <Table>
          <TableHeader><TableRow className="hover:bg-transparent"><TableHead>#</TableHead><TableHead>Go to</TableHead><TableHead>Batch</TableHead><TableHead>To pick</TableHead><TableHead>Picked</TableHead><TableHead>Status</TableHead><TableHead /></TableRow></TableHeader>
          <TableBody>
            {t.lines.map((l) => (
              <TableRow key={l.id} className="align-top">
                <TableCell className="tabular">{l.sequence}</TableCell>
                <TableCell><span className="flex items-center gap-1 font-mono text-base font-semibold"><MapPin className="size-4 text-muted-foreground" />{l.location.full_code}</span></TableCell>
                <TableCell><span className="font-mono text-[13px]">{l.batch.batch_code}</span><div className="text-xs text-muted-foreground">{l.batch.product.name} · {l.batch.grade.name} · order line {l.line_no}</div></TableCell>
                <TableCell><UnitCell q={toPick(l)} />{l.batch.tracks_kg && l.to_pick_kg === null ? <div className="text-xs text-muted-foreground">kg: weigh at pick</div> : null}</TableCell>
                <TableCell><UnitCell q={picked(l)} />{l.scanned ? <div className="text-xs text-success">scanned</div> : null}</TableCell>
                <TableCell><SalesStatusBadge status={l.status} /></TableCell>
                <TableCell>
                  <div className="flex justify-end gap-1">
                    {can('scan') && !DONE_LINE.includes(l.status) && l.status !== 'EXCEPTION' ? <Button size="sm" variant="outline" asChild><Link to={`/picking/${t.id}/scan?line=${l.id}`}><ScanBarcode /> Pick</Link></Button> : null}
                    {can('report_exception') && !DONE_LINE.includes(l.status) ? <Button size="sm" variant="ghost" onClick={() => setExcLine(l)}><AlertTriangle /> Exception</Button> : null}
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
      {t.exceptions.length ? (
        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-3"><CardTitle className="text-sm">Exceptions</CardTitle></CardHeader>
          <ExceptionList rows={t.exceptions} onResolve={setResolving} />
        </Card>
      ) : null}
      {assigning ? <AssignDialog task={t} open onClose={() => setAssigning(false)} /> : null}
      {excLine ? <ExceptionDialog task={t} line={excLine} open onClose={() => setExcLine(null)} /> : null}
      {resolving ? <ResolveDialog exc={resolving} onClose={() => setResolving(null)} /> : null}
      {act.dialogs}
    </>
  )
}

// ------------------------------------------------------------------ scanning interface

export function PickScanPage() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const q = useQuery({ queryKey: ['/picking-tasks', id], queryFn: ({ signal }) => api.get<PickingTask>(`/picking-tasks/${id}`, undefined, signal) })
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const t = q.data
  const open = t.lines.filter((l) => !DONE_LINE.includes(l.status) && l.status !== 'EXCEPTION')
  const current = t.lines.find((l) => l.id === params.get('line') && !DONE_LINE.includes(l.status)) ?? open[0] ?? null
  if (!t.actions.includes('scan')) {
    return (<><PageHeader title={`Scan · ${t.picking_number}`} /><Banner tone="info">{t.status === 'ASSIGNED' ? 'Start the task first.' : `This task is ${t.status.toLowerCase().replaceAll('_', ' ')} or not assigned to you.`} <Link className="text-primary hover:underline" to={`/picking/${t.id}`}>Open the task</Link>.</Banner></>)
  }
  return (
    <>
      <PageHeader title={`Scan · ${t.picking_number}`} description="Scan the batch label (USB scanner or type the code and press Enter). A scan identifies the batch; enter the quantity you actually picked."
        actions={<Button variant="outline" asChild><Link to={`/picking/${t.id}`}><ArrowLeft /> Task</Link></Button>} />
      <div className="mb-3 flex flex-wrap gap-1.5">
        {t.lines.map((l) => (
          <button key={l.id} type="button" onClick={() => setParams({ line: l.id })}
            className={cn('rounded-md border px-2.5 py-1 font-mono text-xs', l.id === current?.id ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground', DONE_LINE.includes(l.status) && 'line-through opacity-60', l.status === 'EXCEPTION' && 'border-destructive text-destructive')}>
            {l.sequence}. {l.location.full_code}
          </button>
        ))}
      </div>
      {current ? <ScanCard key={current.id} task={t} line={current} onDone={() => { const next = open.find((l) => l.id !== current.id); setParams(next ? { line: next.id } : {}) }} /> : (
        <Card className="max-w-xl"><CardContent className="flex flex-col items-start gap-3"><p className="flex items-center gap-2 text-sm"><CheckCircle2 className="size-5 text-success" /> Every line is picked or has an exception.</p><Button asChild><Link to={`/picking/${t.id}`}>Back to the task to complete it</Link></Button></CardContent></Card>
      )}
    </>
  )
}

function ScanCard({ task, line, onDone }: { task: PickingTask; line: PickLine; onDone: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [code, setCode] = useState('')
  const [result, setResult] = useState<ScanResult | null>(null)
  const [crates, setCrates] = useState(String(line.to_pick_crates ?? (line.picked_crates || '')))
  const [kg, setKg] = useState(line.to_pick_kg ?? (toGrams(line.picked_kg) > 0n ? line.picked_kg : ''))
  const [err, setErr] = useState<string | null>(null)
  const [reporting, setReporting] = useState(false)
  const scan = useWrite<string, ScanResult>((c, key) => api.post(`/picking-tasks/${task.id}/lines/${line.id}/scan`, { code: c }, key), ['/picking-tasks'])
  const pick = useWrite<void, PickingTask>((_, key) => api.post(`/picking-tasks/${task.id}/lines/${line.id}/pick`, { picked_crates: Number(crates || 0), picked_kg: kg.trim() || '0' }, key), ORDER_INVALIDATE)
  const verified = line.scanned || result?.matched === true
  const doScan = async () => {
    const v = code.trim()
    if (!v) return
    setErr(null)
    try {
      setResult(await scan.mutateAsync(v))
    } catch (e) {
      setErr(errorMessage(e))
    } finally {
      setCode('')
      inputRef.current?.focus()
    }
  }
  const doPick = async () => {
    setErr(null)
    if (crates.trim() && !/^\d+$/.test(crates.trim())) return setErr('Crates must be a whole number.')
    if (kg.trim() && (!isKg(kg) || kg.trim().startsWith('-'))) return setErr('Kg: up to 3 decimals, 0 or more.')
    if (line.to_pick_crates !== null && Number(crates || 0) > line.to_pick_crates) return setErr(`At most ${line.to_pick_crates} crates are reserved for this line.`)
    if (line.to_pick_kg !== null && toGrams(kg || '0') > toGrams(line.to_pick_kg)) return setErr(`At most ${line.to_pick_kg} kg are reserved for this line.`)
    try {
      const t = await pick.mutateAsync()
      const now = t.lines.find((l) => l.id === line.id)
      toast.success(now?.status === 'PICKED' ? 'Line picked' : 'Partial pick recorded. Report an exception for the shortfall.')
      if (now?.status === 'PICKED') onDone()
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  return (
    <Card className="max-w-2xl">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-3 text-base"><span className="flex items-center gap-1.5 font-mono text-2xl"><MapPin className="size-6 text-primary" />{line.location.full_code}</span><SalesStatusBadge status={line.status} /></CardTitle>
        <p className="text-sm">Pick batch <span className="font-mono font-semibold">{line.batch.batch_code}</span> · {line.batch.product.name} · {line.batch.grade.name}</p>
        <div className="flex gap-6 text-sm"><div><div className="text-xs text-muted-foreground">To pick</div><UnitCell q={toPick(line)} /></div><div><div className="text-xs text-muted-foreground">Picked so far</div><UnitCell q={picked(line)} /></div></div>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {!verified ? (
          <form onSubmit={(e) => { e.preventDefault(); void doScan() }} className="flex gap-2">
            <div className="relative flex-1">
              <ScanBarcode className="pointer-events-none absolute top-1/2 left-3 size-5 -translate-y-1/2 text-muted-foreground" />
              <Input ref={inputRef} autoFocus value={code} onChange={(e) => setCode(e.target.value)} placeholder="Scan batch label" className="h-11 pl-10 font-mono text-base" aria-label="Scanned batch code" autoComplete="off" spellCheck={false} />
            </div>
            <Button type="submit" className="h-11" disabled={scan.isPending || !code.trim()}>{scan.isPending ? <Loader2 className="animate-spin" /> : null} Verify</Button>
          </form>
        ) : <p className="flex items-center gap-2 rounded-md border border-success/30 bg-success/10 px-3 py-2 text-sm text-success"><CheckCircle2 className="size-4" /> Batch {line.batch.batch_code} verified.</p>}
        {result && !result.matched ? (
          <div className="flex flex-col gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">
            <span className="flex items-center gap-2"><XCircle className="size-4" /> {result.message}</span>
            <Button size="sm" variant="outline" className="self-start" onClick={() => setReporting(true)}><AlertTriangle /> Report wrong batch in location</Button>
          </div>
        ) : null}
        {verified ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {line.batch.tracks_crates ? <div className="flex flex-col gap-1"><Label htmlFor="pc">Crates picked</Label><Input id="pc" inputMode="numeric" className="tabular h-11 text-base" value={crates} onChange={(e) => setCrates(e.target.value)} /></div> : null}
            {line.batch.tracks_kg ? <div className="flex flex-col gap-1"><Label htmlFor="pk">Kg picked (weighed)</Label><Input id="pk" inputMode="decimal" className="tabular h-11 text-base" value={kg} onChange={(e) => setKg(e.target.value)} />{line.to_pick_kg === null ? <span className="text-xs text-muted-foreground">Not reserved by weight: enter the measured weight.</span> : null}</div> : null}
          </div>
        ) : null}
        {err ? <p className="text-sm text-destructive" role="alert">{err}</p> : null}
        <div className="flex flex-wrap justify-between gap-2">
          <Button variant="ghost" onClick={() => setReporting(true)}><AlertTriangle /> Report exception</Button>
          {verified ? <Button disabled={pick.isPending} onClick={() => void doPick()}>{pick.isPending ? <Loader2 className="animate-spin" /> : <CheckCheck />} Record pick</Button> : null}
        </div>
      </CardContent>
      {reporting ? <ExceptionDialog task={task} line={line} open scanned={result && !result.matched ? result.scanned_code : undefined} onClose={() => setReporting(false)} /> : null}
    </Card>
  )
}

// ------------------------------------------------------------------ exception management

export function PickingExceptionsPage() {
  const { can } = useAuth()
  const [status, setStatus] = useState('OPEN')
  const [wh, setWh] = useState(ALL)
  const [page, setPage] = useState(1)
  const [resolving, setResolving] = useState<PickException | null>(null)
  const list = useList<PickException>('/picking-exceptions', { status: opt(status), warehouse_id: opt(wh), page, page_size: 25 }, can('picking.read'))
  if (!can('picking.read')) return (<><PageHeader title="Picking exceptions" /><AccessDenied /></>)
  return (
    <>
      <PageHeader title="Picking exceptions" description="Shortages, damaged goods, location discrepancies and wrong batches reported by pickers. Supervisors decide what happens to the reservation." />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="OPEN">Open</SelectItem><SelectItem value="RESOLVED">Resolved</SelectItem><SelectItem value={ALL}>All</SelectItem></SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
        </ListToolbar>
        {list.error ? <ErrorState error={list.error} /> : !list.data ? <Skeleton className="h-40 w-full" /> : list.data.items.length === 0 ? <p className="p-6 text-center text-sm text-muted-foreground">No exceptions.</p> : <ExceptionList rows={list.data.items} onResolve={setResolving} showTask />}
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
      {resolving ? <ResolveDialog exc={resolving} onClose={() => setResolving(null)} /> : null}
    </>
  )
}
