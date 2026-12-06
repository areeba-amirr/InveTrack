import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Ban, Check, CheckCheck, Loader2, PackageCheck, Pencil, Plus, Send, Truck, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Banner, BatchCell, BatchQty, DocStatusBadge, Meta, StatusFilter, StockPicker, Trail, WarehouseFilter } from '@/components/inventory/stockops'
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
import type { BalanceRow, Location, Page, Transfer, TransferStatus } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg, isKg, toGrams } from '@/lib/qty'
import { ALL, opt, useDocActions, usePrefillBalance } from '@/lib/stockops'

import { MovementsTable } from '../inventory/movements'

const STATUSES: TransferStatus[] = ['DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'IN_TRANSIT', 'COMPLETED', 'REJECTED', 'CANCELLED']
const INVALIDATE = ['/transfers', '/inventory/balances', '/inventory/dashboard', '/inventory/summary', '/inventory/movements', '/inventory/locations', '/batches']

function Route({ t }: { t: Transfer }) {
  return (
    <div className="flex items-center gap-1.5 text-xs">
      <span className="font-mono">{t.source_warehouse.code}/{t.source_location.full_code}</span>
      <ArrowRight className="size-3 text-muted-foreground" />
      <span className="font-mono">{t.dest_warehouse.code}/{t.dest_location.full_code}</span>
    </div>
  )
}

export function TransferListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ALL
  const [q, setQ] = useState('')
  const [wh, setWh] = useState(ALL)
  const [kind, setKind] = useState(ALL)
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState('-created_at')
  const list = useList<Transfer>('/transfers', { q, status: opt(status), warehouse_id: opt(wh), kind: opt(kind), sort, page, page_size: 25 }, can('inventory.read'))
  if (!can('inventory.read')) return (<><PageHeader title="Transfers" /><AccessDenied /></>)
  const cols: Column<Transfer>[] = [
    { key: 'no', header: 'Transfer', sortKey: 'transfer_number', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.transfer_number}</div><div className="text-xs text-muted-foreground">{r.kind === 'SAME_WAREHOUSE' ? 'Within warehouse' : 'Between warehouses'}</div></div> },
    { key: 'batch', header: 'Batch', cell: (r) => <BatchCell batch={r.batch} /> },
    { key: 'route', header: 'From → to', cell: (r) => <Route t={r} />, hideBelow: 'md' },
    { key: 'qty', header: 'Quantity', cell: (r) => <BatchQty batch={r.batch} crates={r.crates} kg={r.kg} /> },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <DocStatusBadge status={r.status} /> },
    { key: 'created', header: 'Requested', sortKey: 'created_at', cell: (r) => <div className="text-xs"><div>{r.requested_by?.full_name}</div><div className="tabular text-muted-foreground">{formatDateTime(r.created_at)}</div></div>, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Transfers" description="Move stock between bins, racks, zones or warehouses. The batch and grade never change; stock moves only when a transfer is completed (or dispatched and received)."
        actions={can('transfers.request') ? <Button asChild><Link to="/transfers/new"><Plus /> New transfer</Link></Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Transfer number or batch" />
          <StatusFilter value={status} options={STATUSES} onChange={(v) => { setParams(v === ALL ? {} : { status: v }); setPage(1) }} />
          <Select value={kind} onValueChange={(v) => { setKind(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-48" aria-label="Kind"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>All kinds</SelectItem>
              <SelectItem value="SAME_WAREHOUSE">Within a warehouse</SelectItem>
              <SelectItem value="INTER_WAREHOUSE">Between warehouses</SelectItem>
            </SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/transfers/${r.id}`)} sort={sort} onSort={setSort} empty={{ title: 'No transfers', description: 'Requested transfers appear here.' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

interface Errors { [field: string]: string | undefined }

export function TransferFormPage() {
  const { id } = useParams()
  const { can } = useAuth()
  const [params] = useSearchParams()
  const existing = useQuery({ queryKey: ['/transfers', id], queryFn: ({ signal }) => api.get<Transfer>(`/transfers/${id}`, undefined, signal), enabled: !!id })
  const batchId = existing.data?.batch.id ?? params.get('batch_id')
  const locationId = existing.data?.source_location.id ?? params.get('location_id')
  const prefill = usePrefillBalance(batchId, locationId)
  if (!can('transfers.request')) return (<><PageHeader title="New transfer" /><AccessDenied /></>)
  if (id && existing.error) return <ErrorState error={existing.error} />
  if ((id && !existing.data) || (batchId && locationId && prefill.isPending)) return <Skeleton className="h-96 w-full" />
  return <TransferForm key={id ?? 'new'} existing={existing.data} initialSource={prefill.data ?? null} />
}

function TransferForm({ existing, initialSource }: { existing: Transfer | undefined; initialSource: BalanceRow | null }) {
  const id = existing?.id
  const navigate = useNavigate()
  const [source, setSource] = useState<BalanceRow | null>(initialSource)
  const [destWh, setDestWh] = useState(existing?.dest_warehouse.id ?? initialSource?.warehouse.id ?? '')
  const [destLoc, setDestLoc] = useState(existing?.dest_location.id ?? '')
  const [crates, setCrates] = useState(existing ? String(existing.crates) : '')
  const [kg, setKg] = useState(existing?.kg ?? '')
  const [reason, setReason] = useState(existing?.reason ?? '')
  const [notes, setNotes] = useState(existing?.notes ?? '')
  const [errors, setErrors] = useState<Errors>({})
  const [formError, setFormError] = useState<string | null>(null)

  const locType = source?.is_quarantine ? 'QUARANTINE' : 'BIN'
  const locs = useQuery({
    queryKey: ['/locations', 'transfer-dest', destWh, locType],
    queryFn: ({ signal }) => api.get<Page<Location>>('/locations', { warehouse_id: destWh, location_type: locType, is_active: true, page_size: 500 }, signal),
    enabled: !!destWh && !!source,
  })
  const save = useWrite<{ submit: boolean }, Transfer>(({ submit }, key) => {
    const body = { batch_id: source!.batch_id, source_location_id: source!.location.id, dest_location_id: destLoc, crates: Number(crates || 0), kg: kg || '0', reason, notes: notes || null }
    return id ? api.put(`/transfers/${id}`, { ...body, version: existing?.version }, key) : api.post('/transfers', { ...body, submit }, key)
  }, ['/transfers'])

  const validate = (): boolean => {
    const e: Errors = {}
    if (!source) e.source = 'Choose the stock to move.'
    if (!destLoc) e.dest = 'Choose a destination location.'
    if (source && destLoc === source.location.id) e.dest = 'Destination must differ from the source.'
    const c = crates.trim() === '' ? 0 : Number(crates)
    if (!Number.isInteger(c) || c < 0) e.crates = 'Whole crates, zero or more.'
    if (kg.trim() !== '' && (!isKg(kg) || kg.trim().startsWith('-'))) e.kg = 'Up to 3 decimals, zero or more.'
    if (source && !e.crates && c > source.crates) e.crates = `Only ${formatCrates(source.crates)} on hand.`
    if (source && !e.kg && toGrams(kg) > toGrams(source.kg)) e.kg = `Only ${formatKg(source.kg)} on hand.`
    if (!e.crates && !e.kg && c === 0 && toGrams(kg) === 0n) e.crates = 'Enter crates and/or kg.'
    if (reason.trim().length < 3) e.reason = 'Give a reason (at least 3 characters).'
    setErrors(e)
    return Object.keys(e).length === 0
  }
  const submit = async (asSubmit: boolean) => {
    setFormError(null)
    if (!validate()) return
    try {
      const t = await save.mutateAsync({ submit: asSubmit })
      toast.success(id ? 'Changes saved' : asSubmit ? 'Transfer submitted for approval' : 'Transfer saved as draft')
      navigate(`/transfers/${t.id}`)
    } catch (err) {
      setFormError(errorMessage(err))
    }
  }
  const tracksC = source?.product.track_crates ?? true
  const tracksK = source?.product.track_weight ?? true
  return (
    <>
      <PageHeader title={existing ? `Edit ${existing.transfer_number}` : 'New transfer'} description="Moves part of one batch to another location. The batch, grade and dates stay the same."
        actions={<Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>} />
      <div className="grid max-w-3xl gap-4">
        <Card>
          <CardHeader><CardTitle className="text-base">1. Stock to move</CardTitle></CardHeader>
          <CardContent className="flex flex-col gap-2">
            <StockPicker value={source} onChange={(b) => { setSource(b); setDestLoc(''); if (b) setDestWh(b.warehouse.id) }} />
            {errors.source ? <p className="text-xs text-destructive">{errors.source}</p> : null}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">2. Destination</CardTitle></CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <Label>Warehouse</Label>
              <WarehouseFilter value={destWh} onChange={(v) => { setDestWh(v); setDestLoc('') }} allLabel={null} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="dest">{locType === 'QUARANTINE' ? 'Quarantine location' : 'Bin'}</Label>
              <Select value={destLoc} onValueChange={setDestLoc} disabled={!source || !destWh}>
                <SelectTrigger id="dest" aria-invalid={!!errors.dest}><SelectValue placeholder={locs.isFetching ? 'Loading…' : 'Choose location'} /></SelectTrigger>
                <SelectContent>
                  {(locs.data?.items ?? []).filter((l) => l.id !== source?.location.id).map((l) => <SelectItem key={l.id} value={l.id}>{l.full_code}{l.name ? ` · ${l.name}` : ''}</SelectItem>)}
                </SelectContent>
              </Select>
              {errors.dest ? <p className="text-xs text-destructive">{errors.dest}</p> : null}
              {source?.is_quarantine ? <p className="text-xs text-muted-foreground">Rejected stock can only move between quarantine locations.</p> : null}
            </div>
            {source && destWh && destWh !== source.warehouse.id ? (
              <p className="text-xs text-muted-foreground sm:col-span-2">Between warehouses: after approval the source dispatches (stock is in transit, not saleable) and the destination receives.</p>
            ) : null}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="text-base">3. Quantity and reason</CardTitle></CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            {tracksC ? (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="crates">Crates</Label>
                <Input id="crates" inputMode="numeric" value={crates} onChange={(e) => setCrates(e.target.value)} aria-invalid={!!errors.crates} className="tabular" />
                {errors.crates ? <p className="text-xs text-destructive">{errors.crates}</p> : null}
              </div>
            ) : null}
            {tracksK ? (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="kg">Net weight (kg)</Label>
                <Input id="kg" inputMode="decimal" value={kg} onChange={(e) => setKg(e.target.value)} aria-invalid={!!errors.kg} className="tabular" />
                {errors.kg ? <p className="text-xs text-destructive">{errors.kg}</p> : null}
              </div>
            ) : null}
            <div className="flex flex-col gap-1.5 sm:col-span-2">
              <Label htmlFor="reason">Reason</Label>
              <Input id="reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Consolidate half-empty bins" aria-invalid={!!errors.reason} />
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
          <Button variant={id ? 'default' : 'outline'} disabled={save.isPending} onClick={() => void submit(false)}>{save.isPending ? <Loader2 className="animate-spin" /> : null} {id ? 'Save changes' : 'Save draft'}</Button>
          {id ? null : <Button disabled={save.isPending} onClick={() => void submit(true)}><Send /> Submit for approval</Button>}
        </div>
      </div>
    </>
  )
}

export function TransferDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/transfers', id], queryFn: ({ signal }) => api.get<Transfer>(`/transfers/${id}`, undefined, signal) })
  const act = useDocActions<Transfer>(`/transfers/${id}`, INVALIDATE)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const t = q.data
  const can = (a: string) => t.actions.includes(a)
  const qty = [t.batch.tracks_crates ? formatCrates(t.crates) : null, t.batch.tracks_kg ? formatKg(t.kg) : null].filter(Boolean).join(' · ')
  return (
    <>
      <PageHeader title={t.transfer_number} description={`${t.batch.batch_code} · ${qty}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('edit') ? <Button variant="outline" asChild><Link to={`/transfers/${t.id}/edit`}><Pencil /> Edit</Link></Button> : null}
            {can('submit') ? <Button onClick={() => act.ask('submit', `Submit ${t.transfer_number}?`, 'It will wait for approval. Stock does not move yet.', 'Submit', 'Submitted for approval')}><Send /> Submit</Button> : null}
            {can('reject') ? <Button variant="outline" onClick={() => act.askReason('reject', `Reject ${t.transfer_number}?`, 'Rejected transfers are final. The requester can raise a new one.', 'Reject', 'Transfer rejected', { destructive: true })}><X /> Reject</Button> : null}
            {can('approve') ? <Button onClick={() => act.ask('approve', `Approve ${t.transfer_number}?`, 'Stock still moves only when the transfer is completed (or dispatched and received). Availability is re-checked then.', 'Approve', 'Transfer approved')}><Check /> Approve</Button> : null}
            {can('complete') ? <Button onClick={() => act.ask('complete', `Move ${qty} now?`, `From ${t.source_location.full_code} to ${t.dest_location.full_code}. Both locations are updated in one step.`, 'Complete transfer', 'Transfer completed')}><CheckCheck /> Complete</Button> : null}
            {can('dispatch') ? <Button onClick={() => act.ask('dispatch', `Dispatch ${qty}?`, `Stock leaves ${t.source_warehouse.code}/${t.source_location.full_code} and is in transit (not saleable) until ${t.dest_warehouse.code} receives it.`, 'Dispatch', 'Dispatched — now in transit')}><Truck /> Dispatch</Button> : null}
            {can('receive') ? <Button onClick={() => act.ask('receive', `Receive ${qty}?`, `Into ${t.dest_warehouse.code}/${t.dest_location.full_code}.`, 'Receive', 'Transfer received')}><PackageCheck /> Receive</Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${t.transfer_number}?`, 'No stock moves for a cancelled transfer.', 'Cancel transfer', 'Transfer cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {t.status === 'PENDING_APPROVAL' && !can('approve') ? <Banner tone="info">Waiting for an approver. Requesters cannot approve their own transfers.</Banner> : null}
      {t.status === 'IN_TRANSIT' ? <Banner tone="warning">In transit since {formatDateTime(t.dispatched_at)}: this quantity is in no location and is not saleable until {t.dest_warehouse.code} receives it.</Banner> : null}
      {t.status === 'REJECTED' ? <Banner tone="danger"><strong>Rejected by {t.rejected_by?.full_name}</strong>: {t.rejection_reason}</Banner> : null}
      {t.status === 'CANCELLED' ? <Banner tone="danger"><strong>Cancelled by {t.cancelled_by?.full_name}</strong>: {t.cancel_reason}</Banner> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <Meta label="Status"><DocStatusBadge status={t.status} /></Meta>
                <Meta label="Kind">{t.kind === 'SAME_WAREHOUSE' ? 'Within warehouse' : 'Between warehouses'}</Meta>
                <Meta label="Quantity"><BatchQty batch={t.batch} crates={t.crates} kg={t.kg} /></Meta>
                <Meta label="Batch"><BatchCell batch={t.batch} /></Meta>
                <Meta label="From"><span className="font-mono">{t.source_warehouse.code} / {t.source_location.full_code}</span></Meta>
                <Meta label="To"><span className="font-mono">{t.dest_warehouse.code} / {t.dest_location.full_code}</span></Meta>
                <Meta label="Reason" className="col-span-2">{t.reason}</Meta>
                {t.notes ? <Meta label="Notes" className="col-span-2 md:col-span-4"><span className="font-normal whitespace-pre-wrap">{t.notes}</span></Meta> : null}
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-4"><CardTitle className="text-base">Ledger entries</CardTitle></CardHeader>
            <MovementsTable rows={t.movements} empty="No stock has moved yet." />
          </Card>
        </div>
        <Card>
          <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
          <CardContent>
            <Trail steps={[
              { label: 'Requested', who: t.requested_by, at: t.created_at },
              { label: 'Submitted', who: t.requested_by, at: t.submitted_at },
              { label: 'Approved', who: t.approved_by, at: t.approved_at },
              { label: 'Rejected', who: t.rejected_by, at: t.rejected_at, note: t.rejection_reason },
              ...(t.kind === 'INTER_WAREHOUSE' ? [{ label: 'Dispatched', who: t.dispatched_by, at: t.dispatched_at }] : []),
              { label: t.kind === 'SAME_WAREHOUSE' ? 'Completed' : 'Received', who: t.completed_by, at: t.completed_at },
              { label: 'Cancelled', who: t.cancelled_by, at: t.cancelled_at, note: t.cancel_reason },
            ]} />
          </CardContent>
        </Card>
      </div>
      {act.dialogs}
    </>
  )
}
