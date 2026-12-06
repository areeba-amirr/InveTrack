import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, Check, ClipboardCheck, Loader2, Plus, RefreshCw, RotateCcw, Save, Send } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Banner, BatchQty, DocStatusBadge, Meta, StatusFilter, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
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
import type { CountLine, CountStatus, Location, Page, StockCount } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg, formatSigned, fromGrams, isKg, toGrams } from '@/lib/qty'
import { cn } from '@/lib/utils'
import { ALL, opt, useDocActions } from '@/lib/stockops'

const STATUSES: CountStatus[] = ['OPEN', 'SUBMITTED', 'APPROVED', 'CANCELLED']
const INVALIDATE = ['/stock-counts', '/adjustments', '/inventory/balances', '/inventory/dashboard', '/inventory/summary', '/inventory/movements', '/inventory/locations', '/batches']

function NewCountDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate()
  const [wh, setWh] = useState('')
  const [scope, setScope] = useState(ALL)
  const [notes, setNotes] = useState('')
  const [error, setError] = useState<string | null>(null)
  const locs = useQuery({
    queryKey: ['/locations', 'count-scope', wh],
    queryFn: ({ signal }) => api.get<Page<Location>>('/locations', { warehouse_id: wh, page_size: 500 }, signal),
    enabled: !!wh,
  })
  const create = useWrite<void, StockCount>((_, key) => api.post('/stock-counts', { warehouse_id: wh, location_id: opt(scope) ?? null, notes: notes || null }, key), ['/stock-counts'])
  const submit = async () => {
    if (!wh) return setError('Choose a warehouse.')
    setError(null)
    try {
      const c = await create.mutateAsync()
      toast.success(`${c.count_number} opened with ${c.totals.lines} lines`)
      onClose()
      navigate(`/stock-counts/${c.id}`)
    } catch (err) {
      setError(errorMessage(err))
    }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !o && !create.isPending && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New stock count</DialogTitle>
          <DialogDescription>System quantities in the chosen scope are snapshotted now. Counting never changes stock.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5"><Label>Warehouse</Label><WarehouseFilter value={wh} onChange={(v) => { setWh(v); setScope(ALL) }} allLabel={null} /></div>
          <div className="flex flex-col gap-1.5">
            <Label>Scope</Label>
            <Select value={scope} onValueChange={setScope} disabled={!wh}>
              <SelectTrigger aria-label="Scope"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>Whole warehouse</SelectItem>
                {(locs.data?.items ?? []).map((l) => <SelectItem key={l.id} value={l.id}>{l.full_code} · {l.location_type.toLowerCase()}</SelectItem>)}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">A zone or rack includes every bin below it.</p>
          </div>
          <div className="flex flex-col gap-1.5"><Label htmlFor="cnotes">Notes (optional)</Label><Textarea id="cnotes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
          {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={create.isPending}>Cancel</Button>
          <Button onClick={() => void submit()} disabled={create.isPending}>{create.isPending ? <Loader2 className="animate-spin" /> : null} Start count</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function StockCountListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(ALL)
  const [wh, setWh] = useState(ALL)
  const [page, setPage] = useState(1)
  const [creating, setCreating] = useState(false)
  const list = useList<StockCount>('/stock-counts', { q, status: opt(status), warehouse_id: opt(wh), page, page_size: 25 }, can('inventory.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Stock counts" /><AccessDenied /></>)
  const cols: Column<StockCount>[] = [
    { key: 'no', header: 'Count', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.count_number}</div><div className="text-xs text-muted-foreground">{r.warehouse.code} · {r.scope ? r.scope.full_code : 'whole warehouse'}</div></div> },
    { key: 'progress', header: 'Counted', cell: (r) => <span className="tabular text-sm">{r.totals.counted} / {r.totals.lines}</span> },
    { key: 'var', header: 'Variances', cell: (r) => <span className={cn('tabular text-sm', r.totals.with_variance ? 'font-medium text-warning-foreground dark:text-warning' : 'text-muted-foreground')}>{r.totals.with_variance}</span> },
    { key: 'status', header: 'Status', cell: (r) => <DocStatusBadge status={r.status} /> },
    { key: 'by', header: 'Opened', cell: (r) => <div className="text-xs"><div>{r.created_by?.full_name}</div><div className="tabular text-muted-foreground">{formatDateTime(r.created_at)}</div></div>, hideBelow: 'md' },
  ]
  return (
    <>
      <PageHeader title="Stock counts" description="Physical counts per warehouse or location. Approved variances become stock adjustments; a count never overwrites balances directly."
        actions={can('stock_counts.create') ? <Button onClick={() => setCreating(true)}><Plus /> New count</Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Count number" />
          <StatusFilter value={status} options={STATUSES} onChange={(v) => { setStatus(v); setPage(1) }} />
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(r.status === 'OPEN' ? `/stock-counts/${r.id}` : `/stock-counts/${r.id}/review`)} empty={{ title: 'No stock counts yet' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
      <NewCountDialog open={creating} onClose={() => setCreating(false)} />
    </>
  )
}

type Entry = { crates: string; kg: string; notes: string }

function variance(line: CountLine, e: Entry | undefined): { c: number | null; k: string | null } {
  const pc = e && e.crates.trim() !== '' && Number.isInteger(Number(e.crates)) ? Number(e.crates) : line.physical_crates
  const pk = e && e.kg.trim() !== '' && isKg(e.kg) ? e.kg : line.physical_kg
  const c = line.batch.tracks_crates && pc !== null ? pc - line.system_crates : null
  const k = line.batch.tracks_kg && pk !== null ? fromGrams(toGrams(pk) - toGrams(line.system_kg)) : null
  return { c, k }
}

/** Normalized kg for comparisons ('' -> null; invalid input stays as typed). */
const normKg = (v: string | null): string | null => (v === null || v.trim() === '' ? null : isKg(v) ? fromGrams(toGrams(v)) : v)

/** Count entry (OPEN counts): enter physical crates / kg per line. */
export function StockCountPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/stock-counts', id], queryFn: ({ signal }) => api.get<StockCount>(`/stock-counts/${id}`, undefined, signal) })
  // Unsaved edits only; everything else shows the server's values.
  const [edits, setEdits] = useState<Record<string, Entry>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const save = useWrite<void, StockCount>((_, key) => api.put(`/stock-counts/${id}/lines`, {
    lines: Object.entries(edits).map(([lineId, e]) => ({
      line_id: lineId, physical_crates: e.crates.trim() === '' ? null : Number(e.crates), physical_kg: e.kg.trim() === '' ? null : e.kg.trim(), notes: e.notes || null,
    })),
  }, key), ['/stock-counts'])
  const act = useDocActions<StockCount>(`/stock-counts/${id}`, INVALIDATE)
  const dirty = useMemo(() => q.data?.lines.some((l) => {
    const e = edits[l.id]
    return e && ((e.crates.trim() === '' ? null : Number(e.crates)) !== l.physical_crates || normKg(e.kg) !== normKg(l.physical_kg) || (e.notes || null) !== l.notes)
  }) ?? false, [q.data, edits])

  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const c = q.data
  if (c.status !== 'OPEN') {
    return (<><PageHeader title={c.count_number} /><Banner tone="info">This count is {c.status.toLowerCase().replace('_', ' ')}. <Link className="text-primary hover:underline" to={`/stock-counts/${c.id}/review`}>Open the review</Link>.</Banner></>)
  }
  const editable = c.actions.includes('count')
  const entryOf = (l: CountLine): Entry => edits[l.id] ?? { crates: l.physical_crates === null ? '' : String(l.physical_crates), kg: l.physical_kg ?? '', notes: l.notes ?? '' }
  const set = (l: CountLine, patch: Partial<Entry>) => setEdits((prev) => ({ ...prev, [l.id]: { ...entryOf(l), ...patch } }))
  const validate = (): boolean => {
    const e: Record<string, string> = {}
    for (const l of c.lines) {
      const en = edits[l.id]
      if (!en) continue
      if (en.crates.trim() !== '' && (!Number.isInteger(Number(en.crates)) || Number(en.crates) < 0)) e[l.id] = 'Crates must be a whole number ≥ 0.'
      if (en.kg.trim() !== '' && (!isKg(en.kg) || en.kg.trim().startsWith('-'))) e[l.id] = 'Kg: up to 3 decimals, ≥ 0.'
    }
    setErrors(e)
    return Object.keys(e).length === 0
  }
  const onSave = async (): Promise<boolean> => {
    if (!validate()) return false
    try {
      await save.mutateAsync()
      setEdits({})
      toast.success('Counts saved')
      return true
    } catch (err) {
      toast.error(errorMessage(err))
      return false
    }
  }
  return (
    <>
      <PageHeader title={c.count_number} description={`${c.warehouse.code} · ${c.scope ? c.scope.full_code : 'whole warehouse'} · counting never changes stock`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate('/stock-counts')}><ArrowLeft /> Counts</Button>
            {editable ? <Button variant="outline" onClick={() => void onSave()} disabled={save.isPending || !dirty}>{save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save</Button> : null}
            {c.actions.includes('refresh') ? <Button variant="outline" disabled={dirty} onClick={() => act.ask('refresh', 'Refresh system quantities?', 'Re-reads current balances in scope (for stock that moved since the count started). Your entries are kept.', 'Refresh', 'System quantities refreshed')}><RefreshCw /> Refresh</Button> : null}
            {c.actions.includes('submit') ? <Button disabled={dirty} onClick={() => act.ask('submit', `Submit ${c.count_number} for review?`, `${c.totals.with_variance} line(s) differ from the system. A reviewer approves the variances.`, 'Submit', 'Submitted for review')}><Send /> Submit for review</Button> : null}
            {c.actions.includes('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${c.count_number}?`, 'No adjustments are created.', 'Cancel count', 'Count cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {c.return_reason && c.returned_at ? <Banner tone="warning"><strong>Returned for recount</strong> on {formatDateTime(c.returned_at)}: {c.return_reason}</Banner> : null}
      {dirty ? <Banner tone="info">You have unsaved counts. Save before submitting.</Banner> : null}
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-4"><CardTitle className="text-base">Lines · {c.totals.counted} of {c.totals.lines} counted</CardTitle></CardHeader>
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-10">#</TableHead>
              <TableHead>Location · batch</TableHead>
              <TableHead>System</TableHead>
              <TableHead>Physical crates</TableHead>
              <TableHead>Physical kg</TableHead>
              <TableHead>Variance</TableHead>
              <TableHead className="hidden lg:table-cell">Notes</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {c.lines.map((l) => {
              const e = entryOf(l)
              const v = variance(l, e)
              return (
                <TableRow key={l.id} className="align-top">
                  <TableCell className="tabular text-muted-foreground">{l.line_no}</TableCell>
                  <TableCell><div className="font-mono text-[13px]">{l.location.full_code}</div><div className="font-mono text-xs text-muted-foreground">{l.batch.batch_code}</div><div className="text-xs text-muted-foreground">{l.batch.product.name} · {l.batch.grade.name}</div></TableCell>
                  <TableCell><BatchQty batch={l.batch} crates={l.system_crates} kg={l.system_kg} /></TableCell>
                  <TableCell>{l.batch.tracks_crates ? <Input aria-label={`Physical crates line ${l.line_no}`} inputMode="numeric" className="tabular w-24" value={e.crates} disabled={!editable} onChange={(ev) => set(l, { crates: ev.target.value })} /> : <span className="text-xs text-muted-foreground">n/a</span>}</TableCell>
                  <TableCell>{l.batch.tracks_kg ? <Input aria-label={`Physical kg line ${l.line_no}`} inputMode="decimal" className="tabular w-28" value={e.kg} disabled={!editable} onChange={(ev) => set(l, { kg: ev.target.value })} /> : <span className="text-xs text-muted-foreground">n/a</span>}{errors[l.id] ? <p className="mt-1 text-xs text-destructive">{errors[l.id]}</p> : null}</TableCell>
                  <TableCell><VarianceCell c={v.c} k={v.k} /></TableCell>
                  <TableCell className="hidden lg:table-cell"><Input aria-label={`Notes line ${l.line_no}`} className="w-44" value={e.notes} disabled={!editable} onChange={(ev) => set(l, { notes: ev.target.value })} /></TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </Card>
      {act.dialogs}
    </>
  )
}

function VarianceCell({ c, k }: { c: number | null; k: string | null }) {
  if (c === null && k === null) return <span className="text-xs text-muted-foreground">Not counted</span>
  const tone = (x: number | string | null) => (x === null || Number(x) === 0 ? 'text-muted-foreground' : Number(x) < 0 ? 'text-destructive' : 'text-success')
  return (
    <div className="tabular flex flex-col text-xs leading-tight">
      {c !== null ? <span className={cn('font-medium', tone(c))}>{formatSigned(c, 'crates')} cr</span> : null}
      {k !== null ? <span className={tone(k)}>{formatSigned(k, 'kg')} kg</span> : null}
    </div>
  )
}

/** Review (SUBMITTED) and outcome (APPROVED) of a count. */
export function StockCountReviewPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { can } = useAuth()
  const q = useQuery({ queryKey: ['/stock-counts', id], queryFn: ({ signal }) => api.get<StockCount>(`/stock-counts/${id}`, undefined, signal) })
  const act = useDocActions<StockCount>(`/stock-counts/${id}`, INVALIDATE)
  const [approving, setApproving] = useState(false)
  const [notes, setNotes] = useState('')
  const [applyNow, setApplyNow] = useState(true)
  const approve = useWrite<void, StockCount>((_, key) => api.post(`/stock-counts/${id}/approve`, { review_notes: notes || null, apply: applyNow }, key), INVALIDATE)
  const [approveError, setApproveError] = useState<string | null>(null)
  const [onlyVariance, setOnlyVariance] = useState(true)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const c = q.data
  const lines = onlyVariance ? c.lines.filter((l) => (l.variance_crates ?? 0) !== 0 || Number(l.variance_kg ?? 0) !== 0) : c.lines
  const mayApply = can('adjustments.apply')
  return (
    <>
      <PageHeader title={`Review ${c.count_number}`} description={`${c.warehouse.code} · ${c.scope ? c.scope.full_code : 'whole warehouse'}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate('/stock-counts')}><ArrowLeft /> Counts</Button>
            {c.status === 'OPEN' ? <Button asChild><Link to={`/stock-counts/${c.id}`}><ClipboardCheck /> Continue counting</Link></Button> : null}
            {c.actions.includes('return') ? <Button variant="outline" onClick={() => act.askReason('return', `Return ${c.count_number} for recount?`, 'It goes back to the counters. Nothing changes in stock.', 'Return', 'Returned for recount')}><RotateCcw /> Return</Button> : null}
            {c.actions.includes('approve') ? <Button onClick={() => { setApplyNow(mayApply); setApproveError(null); setApproving(true) }}><Check /> Approve variances</Button> : null}
            {c.actions.includes('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${c.count_number}?`, 'No adjustments are created.', 'Cancel count', 'Count cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {c.status === 'SUBMITTED' && !c.actions.includes('approve') ? <Banner tone="info">Waiting for a reviewer. People who created or submitted a count cannot approve it.</Banner> : null}
      {c.status === 'APPROVED' ? <Banner tone="info">Approved by {c.reviewed_by?.full_name} on {formatDateTime(c.reviewed_at)}. Each variance became one stock adjustment (linked below).</Banner> : null}
      {c.status === 'CANCELLED' ? <Banner tone="danger"><strong>Cancelled by {c.cancelled_by?.full_name}</strong>: {c.cancel_reason}</Banner> : null}
      <Card className="mb-4">
        <CardContent>
          <dl className="grid grid-cols-2 gap-4 md:grid-cols-5">
            <Meta label="Status"><DocStatusBadge status={c.status} /></Meta>
            <Meta label="Lines">{c.totals.counted} / {c.totals.lines} counted</Meta>
            <Meta label="With variance">{c.totals.with_variance}</Meta>
            <Meta label="System total"><span className="tabular">{formatCrates(c.totals.system_crates)} · {formatKg(c.totals.system_kg)}</span></Meta>
            <Meta label="Counted total"><span className="tabular">{formatCrates(c.totals.physical_crates)} · {formatKg(c.totals.physical_kg)}</span></Meta>
            <Meta label="Counted by">{c.submitted_by?.full_name ?? c.created_by?.full_name}</Meta>
            {c.review_notes ? <Meta label="Review notes" className="col-span-2 md:col-span-4">{c.review_notes}</Meta> : null}
          </dl>
        </CardContent>
      </Card>
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar end={<label className="flex items-center gap-2 text-sm"><Checkbox checked={onlyVariance} onCheckedChange={(v) => setOnlyVariance(v === true)} /> Only lines with a variance</label>}>
          <span className="text-sm font-medium">Variance by line</span>
        </ListToolbar>
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-10">#</TableHead>
              <TableHead>Location · batch</TableHead>
              <TableHead>System</TableHead>
              <TableHead>Counted</TableHead>
              <TableHead>Variance</TableHead>
              <TableHead>Adjustment</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {lines.length === 0 ? <TableRow><TableCell colSpan={6} className="py-6 text-center text-sm text-muted-foreground">No variances: the count matches the system.</TableCell></TableRow> : null}
            {lines.map((l) => (
              <TableRow key={l.id} className="align-top">
                <TableCell className="tabular text-muted-foreground">{l.line_no}</TableCell>
                <TableCell><div className="font-mono text-[13px]">{l.location.full_code}</div><div className="font-mono text-xs text-muted-foreground">{l.batch.batch_code}</div>{l.notes ? <div className="text-xs italic text-muted-foreground">{l.notes}</div> : null}</TableCell>
                <TableCell><BatchQty batch={l.batch} crates={l.system_crates} kg={l.system_kg} /></TableCell>
                <TableCell><BatchQty batch={l.batch} crates={l.physical_crates ?? 0} kg={l.physical_kg ?? '0'} /></TableCell>
                <TableCell><VarianceCell c={l.batch.tracks_crates ? l.variance_crates : null} k={l.batch.tracks_kg ? l.variance_kg : null} /></TableCell>
                <TableCell>{l.adjustment_id ? <div className="flex flex-col gap-1"><Link className="font-mono text-[13px] text-primary hover:underline" to={`/adjustments/${l.adjustment_id}`}>{l.adjustment_number}</Link>{l.adjustment_status ? <DocStatusBadge status={l.adjustment_status} /> : null}</div> : <span className="text-xs text-muted-foreground">—</span>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
      <Dialog open={approving} onOpenChange={(o) => !o && !approve.isPending && setApproving(false)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Approve {c.totals.with_variance} variance(s)?</DialogTitle>
            <DialogDescription>One stock adjustment is created per line with a variance. If any balance changed since it was counted, nothing is applied and you will be asked to recount.</DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            <label className={cn('flex items-center gap-2 text-sm', !mayApply && 'text-muted-foreground')}>
              <Checkbox checked={applyNow} disabled={!mayApply} onCheckedChange={(v) => setApplyNow(v === true)} /> Apply the adjustments to stock now
            </label>
            {!mayApply ? <p className="text-xs text-muted-foreground">You cannot apply adjustments; someone with that permission will apply them.</p> : null}
            <div className="flex flex-col gap-1.5"><Label htmlFor="rnotes">Review notes (optional)</Label><Textarea id="rnotes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
            {approveError ? <p className="text-sm text-destructive" role="alert">{approveError}</p> : null}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setApproving(false)} disabled={approve.isPending}>Cancel</Button>
            <Button disabled={approve.isPending} onClick={() => void (async () => {
              setApproveError(null)
              try {
                await approve.mutateAsync()
                toast.success(applyNow ? 'Variances approved and applied' : 'Variances approved; adjustments await application')
                setApproving(false)
              } catch (err) {
                setApproveError(errorMessage(err))
              }
            })()}>{approve.isPending ? <Loader2 className="animate-spin" /> : null} Approve</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {act.dialogs}
    </>
  )
}
