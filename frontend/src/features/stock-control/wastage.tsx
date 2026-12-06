import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, Check, Loader2, Plus, Send, Stamp, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Banner, BatchCell, BatchQty, DocStatusBadge, Meta, Snapshot, StatusFilter, StockPicker, Trail, WarehouseFilter } from '@/components/inventory/stockops'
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
import type { BalanceRow, DocStatus, Wastage, WastageReason } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime, isoToKarachiLocal, karachiLocalToIso } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg, fromGrams, isKg, toGrams } from '@/lib/qty'
import { ALL, opt, useDocActions, usePrefillBalance, WASTAGE_REASONS } from '@/lib/stockops'

import { MovementsTable } from '../inventory/movements'

const STATUSES: DocStatus[] = ['DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'APPLIED', 'REJECTED', 'CANCELLED']
const INVALIDATE = ['/wastage', '/inventory/balances', '/inventory/dashboard', '/inventory/summary', '/inventory/movements', '/inventory/locations', '/batches']

export function WastageListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ALL
  const [q, setQ] = useState('')
  const [wh, setWh] = useState(ALL)
  const [reason, setReason] = useState(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState('-created_at')
  const list = useList<Wastage>('/wastage', {
    q, status: opt(status), warehouse_id: opt(wh), reason: opt(reason), date_from: from || undefined, date_to: to || undefined, sort, page, page_size: 25,
  }, can('inventory.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Wastage" /><AccessDenied /></>)
  const cols: Column<Wastage>[] = [
    { key: 'no', header: 'Record', sortKey: 'wastage_number', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.wastage_number}</div><div className="text-xs text-muted-foreground">{WASTAGE_REASONS[r.reason]}</div></div> },
    { key: 'batch', header: 'Batch', cell: (r) => <BatchCell batch={r.batch} /> },
    { key: 'loc', header: 'Location', cell: (r) => <span className="font-mono text-[13px]">{r.warehouse.code}/{r.location.full_code}</span>, hideBelow: 'md' },
    { key: 'qty', header: 'Lost', sortKey: 'kg', cell: (r) => <BatchQty batch={r.batch} crates={r.crates} kg={r.kg} className="text-destructive" /> },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <DocStatusBadge status={r.status} /> },
    { key: 'when', header: 'Found', sortKey: 'occurred_at', cell: (r) => <div className="text-xs"><div>{r.reported_by?.full_name}</div><div className="tabular text-muted-foreground">{formatDateTime(r.occurred_at)}</div></div>, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Wastage" description="Spoilage, damage and handling losses. Approved wastage is applied as a WASTAGE ledger entry that lowers the balance."
        actions={can('wastage.record') ? <Button asChild><Link to="/wastage/new"><Plus /> Record wastage</Link></Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Record number or batch" />
          <StatusFilter value={status} options={STATUSES} onChange={(v) => { setParams(v === ALL ? {} : { status: v }); setPage(1) }} />
          <Select value={reason} onValueChange={(v) => { setReason(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Reason"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All reasons</SelectItem>
              {Object.entries(WASTAGE_REASONS).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}
            </SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
          <div className="flex items-center gap-1.5">
            <Input type="date" aria-label="Found from" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1) }} className="w-36" />
            <span className="text-xs text-muted-foreground">to</span>
            <Input type="date" aria-label="Found to" value={to} onChange={(e) => { setTo(e.target.value); setPage(1) }} className="w-36" />
          </div>
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/wastage/${r.id}`)} sort={sort} onSort={setSort} empty={{ title: 'No wastage recorded' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

export function WastageCreatePage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const prefill = usePrefillBalance(params.get('batch_id'), params.get('location_id'))
  // undefined = not chosen yet (fall back to the ?batch_id=&location_id= prefill)
  const [picked, setStock] = useState<BalanceRow | null | undefined>(undefined)
  const stock = picked === undefined ? (prefill.data ?? null) : picked
  const [reason, setReason] = useState<WastageReason>('SPOILAGE')
  const [crates, setCrates] = useState('')
  const [kg, setKg] = useState('')
  const [description, setDescription] = useState('')
  const [occurred, setOccurred] = useState(() => isoToKarachiLocal(new Date().toISOString()))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)
  const save = useWrite<{ submit: boolean }, Wastage>(({ submit }, key) => api.post('/wastage', {
    batch_id: stock!.batch_id, location_id: stock!.location.id, crates: Number(crates || 0), kg: kg || '0', reason, description, occurred_at: karachiLocalToIso(occurred), submit,
  }, key), ['/wastage'])
  if (!can('wastage.record')) return (<><PageHeader title="Record wastage" /><AccessDenied /></>)
  const c = crates.trim() === '' ? 0 : Number(crates)
  const submit = async (asSubmit: boolean) => {
    const e: Record<string, string> = {}
    if (!stock) e.stock = 'Choose where the loss happened.'
    if (!Number.isInteger(c) || c < 0) e.crates = 'Whole crates, zero or more.'
    if (kg.trim() !== '' && (!isKg(kg) || kg.trim().startsWith('-'))) e.kg = 'Up to 3 decimals, zero or more.'
    if (stock && !e.crates && c > stock.crates) e.crates = `Only ${formatCrates(stock.crates)} on hand.`
    if (stock && !e.kg && toGrams(kg) > toGrams(stock.kg)) e.kg = `Only ${formatKg(stock.kg)} on hand.`
    if (!e.crates && !e.kg && c === 0 && toGrams(kg) === 0n) e.crates = 'Enter crates and/or kg lost.'
    if (description.trim().length < 3) e.description = 'Describe what happened (at least 3 characters).'
    if (!occurred) e.occurred = 'When was it found?'
    else if (new Date(karachiLocalToIso(occurred)) > new Date(Date.now() + 5 * 60_000)) e.occurred = 'Cannot be in the future.'
    setErrors(e)
    setFormError(null)
    if (Object.keys(e).length) return
    try {
      const w = await save.mutateAsync({ submit: asSubmit })
      toast.success(asSubmit ? 'Wastage submitted for approval' : 'Wastage saved as draft')
      navigate(`/wastage/${w.id}`)
    } catch (err) {
      setFormError(errorMessage(err))
    }
  }
  return (
    <>
      <PageHeader title="Record wastage" description="Report lost stock. Nothing changes until the record is approved and applied."
        actions={<Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>} />
      <div className="grid max-w-3xl gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">1. Where</CardTitle></CardHeader>
          <CardContent className="flex flex-col gap-2">
            <StockPicker value={stock} onChange={setStock} />
            {errors.stock ? <p className="text-xs text-destructive">{errors.stock}</p> : null}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">2. What was lost</CardTitle></CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <Label>Reason</Label>
              <Select value={reason} onValueChange={(v) => setReason(v as WastageReason)}>
                <SelectTrigger aria-label="Reason"><SelectValue /></SelectTrigger>
                <SelectContent>{Object.entries(WASTAGE_REASONS).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="occ">Found at (Asia/Karachi)</Label>
              <Input id="occ" type="datetime-local" value={occurred} onChange={(e) => setOccurred(e.target.value)} aria-invalid={!!errors.occurred} />
              {errors.occurred ? <p className="text-xs text-destructive">{errors.occurred}</p> : null}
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
            {stock && !errors.crates && !errors.kg && Number.isInteger(c) && (kg.trim() === '' || isKg(kg)) ? (
              <p className="tabular text-sm sm:col-span-2"><span className="text-muted-foreground">After applying: </span>{formatCrates(stock.crates - c)} · {formatKg(fromGrams(toGrams(stock.kg) - toGrams(kg)))}</p>
            ) : null}
            <div className="flex flex-col gap-1.5 sm:col-span-2">
              <Label htmlFor="desc">Description (required)</Label>
              <Textarea id="desc" value={description} onChange={(e) => setDescription(e.target.value)} rows={3} placeholder="e.g. Mould found on the top layer of 3 crates" aria-invalid={!!errors.description} />
              {errors.description ? <p className="text-xs text-destructive">{errors.description}</p> : null}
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

export function WastageDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/wastage', id], queryFn: ({ signal }) => api.get<Wastage>(`/wastage/${id}`, undefined, signal) })
  const act = useDocActions<Wastage>(`/wastage/${id}`, INVALIDATE)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const w = q.data
  const can = (x: string) => w.actions.includes(x)
  const short = w.crates > w.current_crates || toGrams(w.kg) > toGrams(w.current_kg)
  return (
    <>
      <PageHeader title={w.wastage_number} description={`${WASTAGE_REASONS[w.reason]} · ${w.batch.batch_code} at ${w.warehouse.code}/${w.location.full_code}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('submit') ? <Button onClick={() => act.ask('submit', `Submit ${w.wastage_number}?`, 'It will wait for approval.', 'Submit', 'Submitted for approval')}><Send /> Submit</Button> : null}
            {can('reject') ? <Button variant="outline" onClick={() => act.askReason('reject', `Reject ${w.wastage_number}?`, 'Rejected records are final and never change stock.', 'Reject', 'Wastage rejected', { destructive: true })}><X /> Reject</Button> : null}
            {can('approve') ? <Button onClick={() => act.ask('approve', `Approve ${w.wastage_number}?`, 'Approval does not change stock. It is applied in a separate step.', 'Approve', 'Wastage approved')}><Check /> Approve</Button> : null}
            {can('apply') ? <Button variant="destructive" onClick={() => act.ask('apply', `Write off this stock?`, 'A WASTAGE ledger entry is written and the balance goes down. This happens once.', 'Apply wastage', 'Wastage applied', { destructive: true })}><Stamp /> Apply</Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${w.wastage_number}?`, 'Nothing changes in stock.', 'Cancel record', 'Wastage cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {w.status === 'PENDING_APPROVAL' && !can('approve') ? <Banner tone="info">Waiting for an approver. Reporters cannot approve their own wastage.</Banner> : null}
      {['APPROVED', 'PENDING_APPROVAL'].includes(w.status) && short ? <Banner tone="warning">Less stock is on hand now than this record writes off. Applying will be refused.</Banner> : null}
      {w.status === 'REJECTED' ? <Banner tone="danger"><strong>Rejected by {w.rejected_by?.full_name}</strong>: {w.rejection_reason}</Banner> : null}
      {w.status === 'CANCELLED' ? <Banner tone="danger"><strong>Cancelled by {w.cancelled_by?.full_name}</strong>: {w.cancel_reason}</Banner> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <Meta label="Status"><DocStatusBadge status={w.status} /></Meta>
                <Meta label="Reason">{WASTAGE_REASONS[w.reason]}</Meta>
                <Meta label="Lost"><BatchQty batch={w.batch} crates={w.crates} kg={w.kg} className="text-destructive" /></Meta>
                <Meta label="Batch"><BatchCell batch={w.batch} /></Meta>
                <Meta label="Found at">{formatDateTime(w.occurred_at)}</Meta>
                {w.status === 'APPLIED' ? (
                  <>
                    <Meta label="Balance before"><Snapshot batch={w.batch} value={w.balance_before} /></Meta>
                    <Meta label="Balance after"><Snapshot batch={w.batch} value={w.balance_after} /></Meta>
                  </>
                ) : (
                  <Meta label="On hand now"><BatchQty batch={w.batch} crates={w.current_crates} kg={w.current_kg} /></Meta>
                )}
                <Meta label="Description" className="col-span-2 md:col-span-4"><span className="font-normal whitespace-pre-wrap">{w.description}</span></Meta>
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Ledger entry</CardTitle></CardHeader>
            <MovementsTable rows={w.movements} empty="Not applied yet." />
          </Card>
        </div>
        <Card>
          <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
          <CardContent>
            <Trail steps={[
              { label: 'Recorded', who: w.reported_by, at: w.created_at },
              { label: 'Submitted', who: w.reported_by, at: w.submitted_at },
              { label: 'Approved', who: w.approved_by, at: w.approved_at },
              { label: 'Rejected', who: w.rejected_by, at: w.rejected_at, note: w.rejection_reason },
              { label: 'Applied', who: w.applied_by, at: w.applied_at },
              { label: 'Cancelled', who: w.cancelled_by, at: w.cancelled_at, note: w.cancel_reason },
            ]} />
          </CardContent>
        </Card>
      </div>
      {act.dialogs}
    </>
  )
}
