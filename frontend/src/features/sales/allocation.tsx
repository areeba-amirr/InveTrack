import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Boxes, Info, Loader2, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { QuarantineBadge } from '@/components/inventory/common'
import { Banner, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { ReasonDialog, type ReasonRequest } from '@/components/procurement/ReasonDialog'
import { BasisCell, SalesStatusBadge, ShortageCell, UnitCell } from '@/components/sales/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList, useOptions, useWrite } from '@/lib/api/hooks'
import type { AllocationResult, Availability, Grade, Product, Reservation, ReservationStatus, SalesOrder } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg } from '@/lib/qty'
import { BASIS_HELP, BASIS_LABEL, ORDER_INVALIDATE } from '@/lib/sales'
import { ALL, opt } from '@/lib/stockops'
import { cn } from '@/lib/utils'

function Bucket({ label, crates, kg, tone, hint }: { label: string; crates: number; kg: string; tone?: string; hint: string }) {
  return (
    <Card className="gap-1 py-3">
      <CardContent className="px-4">
        <div className="text-xs text-muted-foreground">{label}</div>
        <div className={cn('tabular text-lg font-semibold', tone)}>{formatKg(kg)}</div>
        <div className="tabular text-sm">{formatCrates(crates)}</div>
        <div className="text-xs text-muted-foreground">{hint}</div>
      </CardContent>
    </Card>
  )
}

// ------------------------------------------------------------------ availability

export function AvailabilityPage() {
  const { can } = useAuth()
  const products = useOptions<Product>('/products')
  const grades = useOptions<Grade>('/product-grades')
  const warehouses = useOptions<{ id: string; code: string; name: string }>('/warehouses')
  const [product, setProduct] = useState('')
  const [grade, setGrade] = useState(ALL)
  const [wh, setWh] = useState('')
  const productId = product || products.data?.[0]?.id || ''
  const warehouseId = wh || warehouses.data?.[0]?.id || ''
  const q = useQuery({
    queryKey: ['/stock/availability', productId, grade, warehouseId],
    queryFn: ({ signal }) => api.get<Availability>('/stock/availability', { product_id: productId, warehouse_id: warehouseId, grade_id: opt(grade) }, signal),
    enabled: !!productId && !!warehouseId && can('stock.availability'),
  })
  if (!can('stock.availability')) return (<><PageHeader title="Stock availability" /><AccessDenied /></>)
  const t = q.data?.totals
  return (
    <>
      <PageHeader title="Stock availability" description="What can be allocated to customer orders now. Only accepted stock in active bins, not reserved and not past its supplier best-before, is available." />
      <Card className="mb-4 gap-0 py-0">
        <div className="flex flex-col gap-2 p-3 sm:flex-row sm:flex-wrap sm:items-center">
          <Select value={productId} onValueChange={setProduct}>
            <SelectTrigger className="w-full sm:w-56" aria-label="Product"><SelectValue placeholder="Product" /></SelectTrigger>
            <SelectContent>{(products.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={grade} onValueChange={setGrade}>
            <SelectTrigger className="w-full sm:w-44" aria-label="Grade"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>Any saleable grade</SelectItem>{(grades.data ?? []).filter((g) => !g.is_rejection).map((g) => <SelectItem key={g.id} value={g.id}>{g.name}</SelectItem>)}</SelectContent>
          </Select>
          <WarehouseFilter value={warehouseId} onChange={setWh} allLabel={null} />
        </div>
      </Card>
      {q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !t || !q.data ? <Skeleton className="h-96 w-full" /> : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
            <Bucket label="Available" crates={t.available_crates} kg={t.available_kg} tone="text-success" hint="Can be allocated now" />
            <Bucket label="Physical (saleable bins)" crates={t.physical_crates} kg={t.physical_kg} hint="On hand, incl. reserved" />
            <Bucket label="Reserved" crates={t.reserved_crates} kg={t.reserved_kg} hint="Set aside for orders" />
            <Bucket label="Expired" crates={t.expired_crates} kg={t.expired_kg} tone="text-destructive" hint="Best-before passed" />
            <Bucket label="Quarantine" crates={t.quarantine_crates} kg={t.quarantine_kg} tone="text-destructive" hint="Rejected, never saleable" />
            <Bucket label="In transit (inbound)" crates={t.in_transit_crates} kg={t.in_transit_kg} hint="Not yet received" />
            <Bucket label="Awaiting putaway" crates={t.pending_putaway_crates} kg={t.pending_putaway_kg} hint="Not in a bin yet" />
          </div>
          <p className="mb-2 flex items-center gap-1.5 text-xs text-muted-foreground"><Info className="size-3.5" /> These are separate buckets and are never added together. Rows are in allocation order (FEFO, FIFO fallback).</p>
          <Card className="gap-0 overflow-hidden py-0">
            {q.data.rows.length === 0 ? <EmptyState title="No saleable stock of this product here" /> : (
              <Table>
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Order</TableHead><TableHead>Batch · location</TableHead><TableHead>Ranked by</TableHead><TableHead>On hand</TableHead><TableHead>Reserved</TableHead><TableHead>Available</TableHead></TableRow></TableHeader>
                <TableBody>
                  {q.data.rows.map((r) => (
                    <TableRow key={r.balance_id} className={cn('align-top', !r.eligible && 'opacity-70')}>
                      <TableCell className="tabular">{r.rank ?? '—'}</TableCell>
                      <TableCell>
                        <Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${r.batch.id}`}>{r.batch.batch_code}</Link>
                        <div className="text-xs text-muted-foreground">{r.batch.grade.name} · <span className="font-mono">{r.location.full_code}</span> · received {formatBusinessDate(r.received_date)}</div>
                        {r.excluded_reason ? <div className="text-xs text-destructive">Not available: {r.excluded_reason}</div> : null}
                      </TableCell>
                      <TableCell><BasisCell basis={r.allocation_basis} date={r.allocation_date} estimatePassed={r.estimate_passed} /></TableCell>
                      <TableCell><UnitCell q={{ crates: r.batch.tracks_crates ? r.on_hand_crates : null, kg: r.batch.tracks_kg ? r.on_hand_kg : null }} /></TableCell>
                      <TableCell><UnitCell q={{ crates: r.batch.tracks_crates ? r.reserved_crates : null, kg: r.batch.tracks_kg ? r.reserved_kg : null }} /></TableCell>
                      <TableCell><UnitCell q={{ crates: r.batch.tracks_crates ? r.available_crates : null, kg: r.batch.tracks_kg ? r.available_kg : null }} tone={r.eligible ? 'text-success' : ''} /></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </Card>
        </>
      )}
    </>
  )
}

// ------------------------------------------------------------------ batch allocation details

export function AllocationPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { can } = useAuth()
  const order = useQuery({ queryKey: ['/sales-orders', id], queryFn: ({ signal }) => api.get<SalesOrder>(`/sales-orders/${id}`, undefined, signal) })
  const plan = useQuery({
    queryKey: ['/sales-orders', id, 'preview'],
    queryFn: ({ signal }) => api.get<AllocationResult>(`/sales-orders/${id}/allocation-preview`, undefined, signal),
    enabled: !!order.data && !['DRAFT', 'CANCELLED', 'DISPATCHED'].includes(order.data.status) && can('stock.availability'),
  })
  const allocate = useWrite<void, AllocationResult>((_, key) => api.post(`/sales-orders/${id}/allocate`, {}, key), ORDER_INVALIDATE)
  const [result, setResult] = useState<AllocationResult | null>(null)
  if (order.error) return <ErrorState error={order.error} />
  if (!order.data) return <Skeleton className="h-96 w-full" />
  const o = order.data
  const shown = result ?? plan.data
  const run = async () => {
    try {
      const r = await allocate.mutateAsync()
      setResult(r)
      toast[r.fully_allocated ? 'success' : 'warning'](r.fully_allocated ? 'Stock reserved for every line' : 'Reserved what was available; shortages remain')
    } catch (err) {
      toast.error(errorMessage(err))
    }
  }
  return (
    <>
      <PageHeader title={`Allocation · ${o.order_number}`} description={`${o.customer.name} · ${o.warehouse.code}. Batches are chosen First-Expiry-First-Out; without expiry information, First-In-First-Out.`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(`/sales-orders/${o.id}`)}><ArrowLeft /> Order</Button>
            {o.actions.includes('allocate') ? <Button disabled={allocate.isPending} onClick={() => void run()}>{allocate.isPending ? <Loader2 className="animate-spin" /> : <Boxes />} Reserve stock</Button> : null}
          </div>
        } />
      <Card className="mb-4">
        <CardContent className="grid gap-2 text-xs text-muted-foreground md:grid-cols-3">
          {(['BEST_BEFORE', 'ESTIMATED_EXPIRY', 'RECEIVED_DATE'] as const).map((b, i) => <p key={b}><span className="font-medium text-foreground">{i + 1}. {BASIS_LABEL[b]}</span><span className="mt-0.5 block">{BASIS_HELP[b]}</span></p>)}
        </CardContent>
      </Card>
      {result ? <Banner tone={result.fully_allocated ? 'info' : 'warning'}>Reserved just now. Order status: <strong>{result.order_status.toLowerCase().replaceAll('_', ' ')}</strong>.</Banner> : plan.data ? <Banner tone="info">Plan for the still-unreserved quantities. Nothing is reserved until you press “Reserve stock”.</Banner> : null}
      {shown ? (
        <div className="mb-4 flex flex-col gap-4">
          {shown.lines.map((l) => (
            <Card key={l.order_line_id} className="gap-0 overflow-hidden py-0">
              <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2 border-b py-3">
                <div><CardTitle className="text-sm">Line {l.line_no}: {l.product.name} · {l.grade?.name ?? 'any saleable grade'}</CardTitle>{l.message ? <p className="mt-1 text-xs text-destructive">{l.message}</p> : null}</div>
                <div className="flex gap-6 text-xs"><div><div className="text-muted-foreground">Wanted</div><UnitCell q={l.wanted} /></div><div><div className="text-muted-foreground">{shown.mode === 'preview' ? 'Can reserve' : 'Reserved'}</div><UnitCell q={l.allocated} /></div><div><div className="text-muted-foreground">Shortage</div><ShortageCell q={l.shortage} /></div></div>
              </CardHeader>
              {l.pieces.length === 0 ? <p className="p-3 text-sm text-muted-foreground">{l.wanted.crates || (l.wanted.kg && Number(l.wanted.kg)) ? 'No eligible batch.' : 'Already fully reserved.'}</p> : (
                <Table>
                  <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Batch · bin</TableHead><TableHead>Why this batch</TableHead><TableHead>Quantity</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {l.pieces.map((p) => (
                      <TableRow key={`${p.batch.id}-${p.location.id}`} className="align-top">
                        <TableCell><span className="font-mono text-[13px]">{p.batch.batch_code}</span><div className="font-mono text-xs text-muted-foreground">{p.location.full_code}</div></TableCell>
                        <TableCell><BasisCell basis={p.allocation_basis} date={p.allocation_date} estimatePassed={p.estimate_passed} rank={p.rank} /></TableCell>
                        <TableCell><UnitCell q={{ crates: l.wanted.crates !== null ? p.crates : null, kg: l.wanted.kg !== null ? p.kg : null }} /></TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </Card>
          ))}
        </div>
      ) : plan.error ? <ErrorState error={plan.error} /> : o.reservations.length === 0 ? <Skeleton className="h-40 w-full" /> : null}
      {o.reservations.length ? <ReservationTable rows={o.reservations} title="Reservations of this order" /> : null}
    </>
  )
}

// ------------------------------------------------------------------ reservations

function ReservationTable({ rows, title, onRelease }: { rows: Reservation[]; title: string; onRelease?: (r: Reservation) => void }) {
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <CardHeader className="border-b py-3"><CardTitle className="text-sm">{title}</CardTitle></CardHeader>
      <Table>
        <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Order · line</TableHead><TableHead>Batch · bin</TableHead><TableHead>Ranked by</TableHead><TableHead>Reserved</TableHead><TableHead>Consumed</TableHead><TableHead>Released</TableHead><TableHead>Still reserved</TableHead><TableHead>Status</TableHead>{onRelease ? <TableHead /> : null}</TableRow></TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.id} className="align-top">
              <TableCell><Link className="font-mono text-[13px] text-primary hover:underline" to={`/sales-orders/${r.order_id}`}>{r.order_number}</Link><div className="text-xs text-muted-foreground">line {r.line_no}</div></TableCell>
              <TableCell><span className="font-mono text-[13px]">{r.batch.batch_code}</span><div className="font-mono text-xs text-muted-foreground">{r.warehouse.code}/{r.location.full_code}</div>{r.batch.is_quarantine ? <QuarantineBadge /> : null}</TableCell>
              <TableCell><BasisCell basis={r.allocation_basis} date={r.allocation_date} estimatePassed={r.estimate_passed} rank={r.allocation_rank} /></TableCell>
              <TableCell><UnitCell q={{ crates: r.reserved_crates, kg: r.reserved_kg }} /></TableCell>
              <TableCell><UnitCell q={{ crates: r.consumed_crates, kg: r.consumed_kg }} /></TableCell>
              <TableCell><UnitCell q={{ crates: r.released_crates, kg: r.released_kg }} />{r.release_reason ? <div className="text-xs italic text-muted-foreground">{r.release_reason}</div> : null}</TableCell>
              <TableCell><UnitCell q={{ crates: r.remaining_crates, kg: r.remaining_kg }} tone="font-medium" /></TableCell>
              <TableCell><SalesStatusBadge status={r.status} /><div className="tabular mt-1 text-xs text-muted-foreground">{formatDateTime(r.created_at)}</div></TableCell>
              {onRelease ? <TableCell>{r.actions.includes('release') ? <Button size="sm" variant="outline" onClick={() => onRelease(r)}><Undo2 /> Release</Button> : null}</TableCell> : null}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  )
}

const RES_STATUSES: ReservationStatus[] = ['ACTIVE', 'PARTIALLY_CONSUMED', 'CONSUMED', 'RELEASED', 'CANCELLED']

export function ReservationsPage() {
  const { can } = useAuth()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('OPEN')
  const [wh, setWh] = useState(ALL)
  const [page, setPage] = useState(1)
  const [reason, setReason] = useState<ReasonRequest | null>(null)
  const statusQuery = status === 'OPEN' ? ['ACTIVE', 'PARTIALLY_CONSUMED'] : status === ALL ? undefined : [status]
  const list = useList<Reservation>('/reservations', { q, status: statusQuery, warehouse_id: opt(wh), page, page_size: 50 }, can('sales_orders.read'))
  const release = useWrite<{ id: string; reason: string }, Reservation>(({ id, reason: r }, key) => api.post(`/reservations/${id}/release`, { reason: r }, key), ORDER_INVALIDATE)
  if (!can('sales_orders.read')) return (<><PageHeader title="Reservations" /><AccessDenied /></>)
  const onRelease = (r: Reservation) => setReason({
    title: `Release ${formatCrates(r.remaining_crates)} · ${formatKg(r.remaining_kg)} of ${r.batch.batch_code}?`,
    description: `Gives the stock back to available stock. ${r.order_number} line ${r.line_no} will show a shortage until it is allocated again. Physical stock does not change.`,
    confirmLabel: 'Release', destructive: true,
    onConfirm: async (txt) => { await release.mutateAsync({ id: r.id, reason: txt }); toast.success('Reservation released') },
  })
  return (
    <>
      <PageHeader title="Reservations" description="Stock set aside for confirmed orders. Reserving and releasing never change physical stock; dispatch consumes reservations." />
      <Card className="mb-3 gap-0 py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Order number or batch" />
          <div className="flex items-center gap-1.5">
            <Label className="sr-only">Status</Label>
            <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1) }}>
              <SelectTrigger className="w-full sm:w-52" aria-label="Status"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="OPEN">Open (still reserved)</SelectItem>
                <SelectItem value={ALL}>All statuses</SelectItem>
                {RES_STATUSES.map((s) => <SelectItem key={s} value={s}>{s.replaceAll('_', ' ').toLowerCase()}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
        </ListToolbar>
      </Card>
      {list.error ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> : !list.data ? <Skeleton className="h-64 w-full" /> : list.data.items.length === 0 ? <EmptyState title="No reservations match" /> : (
        <>
          <ReservationTable rows={list.data.items} title={`${list.data.total} reservation(s)`} onRelease={can('reservations.release') ? onRelease : undefined} />
          <Pagination page={page} pageSize={50} total={list.data.total} onPage={setPage} />
        </>
      )}
      <ReasonDialog request={reason} onClose={() => setReason(null)} />
    </>
  )
}

