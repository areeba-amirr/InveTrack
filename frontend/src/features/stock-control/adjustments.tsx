import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, Check, Loader2, Plus, Send, Stamp, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Banner, BatchCell, BatchQty, DocStatusBadge, Meta, SignedQty, Snapshot, StatusFilter, StockPicker, Trail, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useList, useWrite } from '@/lib/api/hooks'
import type { Adjustment, AdjustmentType, BalanceRow, DocStatus } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg, fromGrams, isKg, toGrams } from '@/lib/qty'
import { ADJUSTMENT_TYPES, ALL, opt, useDocActions, usePrefillBalance } from '@/lib/stockops'

import { MovementsTable } from '../inventory/movements'

const STATUSES: DocStatus[] = ['DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'APPLIED', 'REJECTED', 'CANCELLED']
const INVALIDATE = ['/adjustments', '/inventory/balances', '/inventory/dashboard', '/inventory/summary', '/inventory/movements', '/inventory/locations', '/batches', '/stock-counts']

export function AdjustmentListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ALL
  const [q, setQ] = useState('')
  const [wh, setWh] = useState(ALL)
  const [source, setSource] = useState(ALL)
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState('-created_at')
  const list = useList<Adjustment>('/adjustments', {
    q, status: opt(status), warehouse_id: opt(wh), from_count: source === ALL ? undefined : source === 'count', sort, page, page_size: 25,
  }, can('inventory.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Stock adjustments" /><AccessDenied /></>)
  const cols: Column<Adjustment>[] = [
    { key: 'no', header: 'Adjustment', sortKey: 'adjustment_number', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.adjustment_number}</div><div className="text-xs text-muted-foreground">{r.stock_count_number ? `From count ${r.stock_count_number}` : ADJUSTMENT_TYPES[r.adjustment_type]}</div></div> },
    { key: 'batch', header: 'Batch', cell: (r) => <BatchCell batch={r.batch} /> },
    { key: 'loc', header: 'Location', cell: (r) => <span className="font-mono text-[13px]">{r.warehouse.code}/{r.location.full_code}</span>, hideBelow: 'md' },
    { key: 'delta', header: 'Change', cell: (r) => <SignedQty batch={r.batch} crates={r.crates_delta} kg={r.kg_delta} /> },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <DocStatusBadge status={r.status} /> },
    { key: 'by', header: 'Requested', sortKey: 'created_at', cell: (r) => <div className="text-xs"><div>{r.requested_by?.full_name}</div><div className="tabular text-muted-foreground">{formatDateTime(r.created_at)}</div></div>, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Stock adjustments" description="Approved corrections of a balance. Applying one writes a new ledger entry; history is never edited."
        actions={can('adjustments.request') ? <Button asChild><Link to="/adjustments/new"><Plus /> New adjustment</Link></Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Adjustment number or batch" />
          <StatusFilter value={status} options={STATUSES} onChange={(v) => { setParams(v === ALL ? {} : { status: v }); setPage(1) }} />
          <Select value={source} onValueChange={(v) => { setSource(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-44" aria-label="Source"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All sources</SelectItem>
              <SelectItem value="manual">Manual</SelectItem>
              <SelectItem value="count">From stock counts</SelectItem>
            </SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/adjustments/${r.id}`)} sort={sort} onSort={setSort} empty={{ title: 'No adjustments' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

type Direction = 'decrease' | 'increase'

export function AdjustmentCreatePage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const prefill = usePrefillBalance(params.get('batch_id'), params.get('location_id'))
  // undefined = not chosen yet (fall back to the ?batch_id=&location_id= prefill)
  const [picked, setStock] = useState<BalanceRow | null | undefined>(undefined)
  const stock = picked === undefined ? (prefill.data ?? null) : picked
  const [type, setType] = useState<AdjustmentType>('QUANTITY_CORRECTION')
  const [dir, setDir] = useState<Direction>('decrease')
  const [crates, setCrates] = useState('')
  const [kg, setKg] = useState('')
  const [reason, setReason] = useState('')
  const [notes, setNotes] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)
  const save = useWrite<{ submit: boolean; crates: number; kg: string }, Adjustment>(({ submit, crates: c, kg: k }, key) => api.post('/adjustments', {
    batch_id: stock!.batch_id, location_id: stock!.location.id, adjustment_type: type, crates_delta: c, kg_delta: k, reason, notes: notes || null, submit,
  }, key), ['/adjustments'])
  if (!can('adjustments.request')) return (<><PageHeader title="New adjustment" /><AccessDenied /></>)

  const sign = dir === 'decrease' ? -1 : 1
  const c = crates.trim() === '' ? 0 : Number(crates)
  const kgOk = kg.trim() === '' || (isKg(kg) && !kg.trim().startsWith('-'))
  const after = stock && Number.isInteger(c) && kgOk ? { crates: stock.crates + sign * c, kg: fromGrams(toGrams(stock.kg) + BigInt(sign) * toGrams(kg)) } : null
  const submit = async (asSubmit: boolean) => {
    const e: Record<string, string> = {}
    if (!stock) e.stock = 'Choose the balance to correct.'
    if (!Number.isInteger(c) || c < 0) e.crates = 'Whole crates, zero or more.'
    if (!kgOk) e.kg = 'Up to 3 decimals, zero or more.'
    if (!e.crates && !e.kg && c === 0 && toGrams(kg) === 0n) e.crates = 'Enter the change in crates and/or kg.'
    if (after && (after.crates < 0 || after.kg.startsWith('-'))) e.crates = 'This would make stock negative.'
    if (reason.trim().length < 3) e.reason = 'A reason is required (at least 3 characters).'
    setErrors(e)
    setFormError(null)
    if (Object.keys(e).length) return
    try {
      const a = await save.mutateAsync({ submit: asSubmit, crates: sign * c, kg: fromGrams(BigInt(sign) * toGrams(kg)) })
      toast.success(asSubmit ? 'Adjustment submitted for approval' : 'Adjustment saved as draft')
      navigate(`/adjustments/${a.id}`)
    } catch (err) {
      setFormError(errorMessage(err))
    }
  }
  return (
    <>
      <PageHeader title="New stock adjustment" description="Correct one batch's balance at one location. Needs approval, then is applied as a ledger entry."
        actions={<Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>} />
      <div className="grid max-w-3xl gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">1. Balance to correct</CardTitle></CardHeader>
          <CardContent className="flex flex-col gap-2">
            <StockPicker value={stock} onChange={setStock} />
            {errors.stock ? <p className="text-xs text-destructive">{errors.stock}</p> : null}
            <p className="text-xs text-muted-foreground">Lists balances that currently hold stock. Stock found in another bin is usually a misplacement: move it with a transfer.</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">2. Change</CardTitle></CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <Label>Direction</Label>
              <Select value={dir} onValueChange={(v) => setDir(v as Direction)}>
                <SelectTrigger aria-label="Direction"><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem value="decrease">Decrease (less on hand)</SelectItem><SelectItem value="increase">Increase (more on hand)</SelectItem></SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label>Type</Label>
              <Select value={type} onValueChange={(v) => setType(v as AdjustmentType)}>
                <SelectTrigger aria-label="Adjustment type"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(ADJUSTMENT_TYPES).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            {stock?.product.track_crates ?? true ? (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="crates">Crates</Label>
                <Input id="crates" inputMode="numeric" value={crates} onChange={(e) => setCrates(e.target.value)} aria-invalid={!!errors.crates} className="tabular" />
                {errors.crates ? <p className="text-xs text-destructive">{errors.crates}</p> : null}
              </div>
            ) : null}
            {stock?.product.track_weight ?? true ? (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="kg">Weight (kg)</Label>
                <Input id="kg" inputMode="decimal" value={kg} onChange={(e) => setKg(e.target.value)} aria-invalid={!!errors.kg} className="tabular" />
                {errors.kg ? <p className="text-xs text-destructive">{errors.kg}</p> : null}
              </div>
            ) : null}
            {stock && after ? (
              <p className="tabular text-sm sm:col-span-2">
                <span className="text-muted-foreground">On hand </span>{formatCrates(stock.crates)} · {formatKg(stock.kg)}
                <span className="text-muted-foreground"> → after </span><strong className={after.crates < 0 || after.kg.startsWith('-') ? 'text-destructive' : ''}>{formatCrates(after.crates)} · {formatKg(after.kg)}</strong>
              </p>
            ) : null}
            <div className="flex flex-col gap-1.5 sm:col-span-2">
              <Label htmlFor="reason">Reason (required)</Label>
              <Input id="reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Crates miscounted at putaway" aria-invalid={!!errors.reason} />
              {errors.reason ? <p className="text-xs text-destructive">{errors.reason}</p> : null}
            </div>
            <div className="flex flex-col gap-1.5 sm:col-span-2">
              <Label htmlFor="notes">Notes (optional)</Label>
              <Textarea id="notes" value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </div>
          </CardContent>
        </Card>
        {formError ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{formError}</p> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" disabled={save.isPending} onClick={() => void submit(false)}>{save.isPending ? <Loader2 className="animate-spin" /> : null} Save draft</Button>
          <Button disabled={save.isPending} onClick={() => void submit(true)}><Send /> Submit for approval</Button>
        </div>
      </div>
    </>
  )
}

export function AdjustmentDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/adjustments', id], queryFn: ({ signal }) => api.get<Adjustment>(`/adjustments/${id}`, undefined, signal) })
  const act = useDocActions<Adjustment>(`/adjustments/${id}`, INVALIDATE)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const a = q.data
  const can = (x: string) => a.actions.includes(x)
  const afterIfApplied = { crates: a.current_crates + a.crates_delta, kg: fromGrams(toGrams(a.current_kg) + toGrams(a.kg_delta)) }
  const stale = a.expected && (a.expected.crates !== a.current_crates || toGrams(a.expected.kg) !== toGrams(a.current_kg)) && a.status === 'APPROVED'
  return (
    <>
      <PageHeader title={a.adjustment_number} description={`${a.batch.batch_code} at ${a.warehouse.code}/${a.location.full_code}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('submit') ? <Button onClick={() => act.ask('submit', `Submit ${a.adjustment_number}?`, 'It will wait for approval.', 'Submit', 'Submitted for approval')}><Send /> Submit</Button> : null}
            {can('reject') ? <Button variant="outline" onClick={() => act.askReason('reject', `Reject ${a.adjustment_number}?`, 'Rejected adjustments are final and never change stock.', 'Reject', 'Adjustment rejected', { destructive: true })}><X /> Reject</Button> : null}
            {can('approve') ? <Button onClick={() => act.ask('approve', `Approve ${a.adjustment_number}?`, 'Approval does not change stock. It is applied in a separate step.', 'Approve', 'Adjustment approved')}><Check /> Approve</Button> : null}
            {can('apply') ? <Button onClick={() => act.ask('apply', `Apply ${a.adjustment_number} to stock?`, 'A ledger entry is written and the balance changes. This happens once and cannot be undone (correct it with another adjustment).', 'Apply', 'Adjustment applied')}><Stamp /> Apply</Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${a.adjustment_number}?`, 'Nothing changes in stock.', 'Cancel adjustment', 'Adjustment cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {a.status === 'PENDING_APPROVAL' && !can('approve') ? <Banner tone="info">Waiting for an approver. Requesters cannot approve their own adjustments.</Banner> : null}
      {stale ? <Banner tone="warning">The balance has changed since it was counted (counted {formatCrates(a.expected!.crates)} · {formatKg(a.expected!.kg)}). Applying will be refused; recount instead.</Banner> : null}
      {a.status === 'REJECTED' ? <Banner tone="danger"><strong>Rejected by {a.rejected_by?.full_name}</strong>: {a.rejection_reason}</Banner> : null}
      {a.status === 'CANCELLED' ? <Banner tone="danger"><strong>Cancelled by {a.cancelled_by?.full_name}</strong>: {a.cancel_reason}</Banner> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <Meta label="Status"><DocStatusBadge status={a.status} /></Meta>
                <Meta label="Type">{ADJUSTMENT_TYPES[a.adjustment_type]}</Meta>
                <Meta label="Change"><SignedQty batch={a.batch} crates={a.crates_delta} kg={a.kg_delta} /></Meta>
                <Meta label="Batch"><BatchCell batch={a.batch} /></Meta>
                {a.status === 'APPLIED' ? (
                  <>
                    <Meta label="Balance before"><Snapshot batch={a.batch} value={a.balance_before} /></Meta>
                    <Meta label="Balance after"><Snapshot batch={a.batch} value={a.balance_after} /></Meta>
                  </>
                ) : (
                  <>
                    <Meta label="On hand now"><BatchQty batch={a.batch} crates={a.current_crates} kg={a.current_kg} /></Meta>
                    <Meta label="After applying"><BatchQty batch={a.batch} crates={afterIfApplied.crates} kg={afterIfApplied.kg} className={afterIfApplied.crates < 0 || afterIfApplied.kg.startsWith('-') ? 'text-destructive' : ''} /></Meta>
                  </>
                )}
                {a.stock_count_id ? <Meta label="Stock count"><Link className="font-mono text-primary hover:underline" to={`/stock-counts/${a.stock_count_id}/review`}>{a.stock_count_number}</Link></Meta> : null}
                {a.expected ? <Meta label="Counted system qty"><Snapshot batch={a.batch} value={a.expected} /></Meta> : null}
                <Meta label="Reason" className="col-span-2 md:col-span-4">{a.reason}</Meta>
                {a.notes ? <Meta label="Notes" className="col-span-2 md:col-span-4"><span className="font-normal whitespace-pre-wrap">{a.notes}</span></Meta> : null}
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Ledger entries</CardTitle></CardHeader>
            <MovementsTable rows={a.movements} empty="Not applied yet." />
          </Card>
        </div>
        <Card>
          <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
          <CardContent>
            <Trail steps={[
              { label: 'Requested', who: a.requested_by, at: a.created_at },
              { label: 'Submitted', who: a.requested_by, at: a.submitted_at },
              { label: 'Approved', who: a.approved_by, at: a.approved_at },
              { label: 'Rejected', who: a.rejected_by, at: a.rejected_at, note: a.rejection_reason },
              { label: 'Applied', who: a.applied_by, at: a.applied_at },
              { label: 'Cancelled', who: a.cancelled_by, at: a.cancelled_at, note: a.cancel_reason },
            ]} />
          </CardContent>
        </Card>
      </div>
      {act.dialogs}
    </>
  )
}
