import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Ban, CheckCheck, Loader2, Plus, Truck } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { toast } from 'sonner'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { Banner, Meta, Trail, WarehouseFilter } from '@/components/inventory/stockops'
import { PageHeader } from '@/components/PageHeader'
import { SalesStatusBadge, UnitCell } from '@/components/sales/common'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { api } from '@/lib/api/client'
import { useList, useWrite } from '@/lib/api/hooks'
import type { DispatchDoc, Dispatchable, DispatchStatus, OrderListItem } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatDateTime } from '@/lib/format'
import { errorMessage } from '@/lib/forms'
import { formatCrates, formatKg, isKg, toGrams } from '@/lib/qty'
import { ORDER_INVALIDATE } from '@/lib/sales'
import { ALL, opt, useDocActions } from '@/lib/stockops'

import { MovementsTable } from '../inventory/movements'

const STATUSES: DispatchStatus[] = ['DRAFT', 'READY', 'DISPATCHED', 'CANCELLED']

export function DispatchListPage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState(ALL)
  const [wh, setWh] = useState(ALL)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const list = useList<DispatchDoc>('/dispatches', { q, status: status === ALL ? undefined : [status], warehouse_id: opt(wh), date_from: from || undefined, date_to: to || undefined, page, page_size: 25 }, can('sales_orders.read'))
  if (!can('sales_orders.read')) return (<><PageHeader title="Dispatch" /><AccessDenied /></>)
  const cols: Column<DispatchDoc>[] = [
    { key: 'no', header: 'Dispatch', cell: (r) => <div><div className="font-mono text-[13px] font-medium">{r.dispatch_number}</div><div className="font-mono text-xs text-muted-foreground">{r.order_number}</div></div> },
    { key: 'cust', header: 'Customer', cell: (r) => <div><div>{r.customer.name}</div><div className="text-xs text-muted-foreground">{r.warehouse.code}</div></div> },
    { key: 'veh', header: 'Vehicle · driver', cell: (r) => <div className="text-xs"><div>{r.vehicle_no ?? '—'}</div><div className="text-muted-foreground">{r.driver_name ?? ''}</div></div>, hideBelow: 'md' },
    { key: 'qty', header: 'Quantity', cell: (r) => <span className="tabular text-xs">{formatCrates(r.total_crates)} · {formatKg(r.total_kg)}</span> },
    { key: 'status', header: 'Status', cell: (r) => <SalesStatusBadge status={r.status} /> },
    { key: 'at', header: 'Dispatched', cell: (r) => <span className="tabular text-xs">{formatDateTime(r.dispatched_at) ?? '—'}</span>, hideBelow: 'lg' },
  ]
  return (
    <>
      <PageHeader title="Dispatch" description="Only picked stock can be dispatched. Confirming a dispatch removes the stock from its bins through the inventory ledger."
        actions={can('dispatch.create') ? <Button asChild><Link to="/dispatches/new"><Plus /> New dispatch</Link></Button> : null} />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1) }} placeholder="Dispatch, order, customer or vehicle" />
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1) }}>
            <SelectTrigger className="w-full sm:w-40" aria-label="Status"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value={ALL}>All statuses</SelectItem>{STATUSES.map((s) => <SelectItem key={s} value={s}>{s.toLowerCase()}</SelectItem>)}</SelectContent>
          </Select>
          <WarehouseFilter value={wh} onChange={(v) => { setWh(v); setPage(1) }} />
          <div className="flex items-center gap-1.5">
            <Input type="date" aria-label="Dispatched from" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1) }} className="w-36" />
            <span className="text-xs text-muted-foreground">to</span>
            <Input type="date" aria-label="Dispatched to" value={to} onChange={(e) => { setTo(e.target.value); setPage(1) }} className="w-36" />
          </div>
        </ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()}
          onRowClick={(r) => navigate(`/dispatches/${r.id}`)} empty={{ title: 'No dispatches' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={25} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

interface Pick { include: boolean; crates: string; kg: string }

export function DispatchCreatePage() {
  const { can } = useAuth()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const orderId = params.get('order') ?? ''
  const orders = useList<OrderListItem>('/sales-orders', { status: ['PICKING', 'PARTIALLY_DISPATCHED'], page_size: 100 }, can('dispatch.create'))
  const rows = useQuery({ queryKey: ['/dispatches', 'dispatchable', orderId], queryFn: ({ signal }) => api.get<Dispatchable[]>(`/sales-orders/${orderId}/dispatchable`, undefined, signal), enabled: !!orderId && can('dispatch.create') })
  if (!can('dispatch.create')) return (<><PageHeader title="New dispatch" /><AccessDenied /></>)
  return (
    <>
      <PageHeader title="New dispatch" description="Choose what leaves now. You can dispatch part of the picked stock and the rest later." actions={<Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>} />
      <Card className="mb-4 max-w-xl">
        <CardContent className="flex flex-col gap-1.5">
          <Label>Sales order</Label>
          <Select value={orderId} onValueChange={(v) => setParams({ order: v })}>
            <SelectTrigger aria-label="Sales order"><SelectValue placeholder={orders.isPending ? 'Loading…' : 'Orders with picked stock'} /></SelectTrigger>
            <SelectContent>{(orders.data?.items ?? []).map((o) => <SelectItem key={o.id} value={o.id}>{o.order_number} · {o.customer.name}</SelectItem>)}</SelectContent>
          </Select>
        </CardContent>
      </Card>
      {!orderId ? null : rows.error ? <ErrorState error={rows.error} /> : !rows.data ? <Skeleton className="h-40 w-full" /> : rows.data.length === 0 ? <EmptyState title="Nothing picked is waiting for dispatch" description="Complete a picking task for this order first." /> : <DispatchForm key={orderId} orderId={orderId} rows={rows.data} />}
    </>
  )
}

function DispatchForm({ orderId, rows }: { orderId: string; rows: Dispatchable[] }) {
  const navigate = useNavigate()
  const [picks, setPicks] = useState<Record<string, Pick>>(() => Object.fromEntries(rows.map((r) => [r.picking_line_id, { include: true, crates: String(r.remaining_crates), kg: r.remaining_kg }])))
  const [vehicle, setVehicle] = useState('')
  const [driver, setDriver] = useState('')
  const [phone, setPhone] = useState('')
  const [reference, setReference] = useState('')
  const [notes, setNotes] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const create = useWrite<void, DispatchDoc>((_, key) => api.post('/dispatches', {
    order_id: orderId, vehicle_no: vehicle || null, driver_name: driver || null, driver_phone: phone || null, reference: reference || null, notes: notes || null,
    lines: rows.filter((r) => picks[r.picking_line_id].include).map((r) => ({ picking_line_id: r.picking_line_id, crates: Number(picks[r.picking_line_id].crates || 0), kg: picks[r.picking_line_id].kg.trim() || '0' })),
  }, key), ORDER_INVALIDATE)
  const set = (id: string, p: Partial<Pick>) => setPicks((x) => ({ ...x, [id]: { ...x[id], ...p } }))
  const submit = async () => {
    setErr(null)
    const chosen = rows.filter((r) => picks[r.picking_line_id].include)
    if (!chosen.length) return setErr('Choose at least one line.')
    for (const r of chosen) {
      const p = picks[r.picking_line_id]
      if (p.crates.trim() && !/^\d+$/.test(p.crates.trim())) return setErr(`${r.batch.batch_code}: crates must be a whole number.`)
      if (p.kg.trim() && (!isKg(p.kg) || p.kg.trim().startsWith('-'))) return setErr(`${r.batch.batch_code}: kg up to 3 decimals.`)
      if (Number(p.crates || 0) > r.remaining_crates || toGrams(p.kg || '0') > toGrams(r.remaining_kg)) return setErr(`${r.batch.batch_code}: more than the picked quantity left.`)
      if (Number(p.crates || 0) === 0 && toGrams(p.kg || '0') === 0n) return setErr(`${r.batch.batch_code}: enter crates and/or kg.`)
    }
    try {
      const d = await create.mutateAsync()
      toast.success(`${d.dispatch_number} created as draft`)
      navigate(`/dispatches/${d.id}`)
    } catch (e) {
      setErr(errorMessage(e))
    }
  }
  return (
    <div className="grid max-w-5xl gap-4">
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Picked stock to dispatch</CardTitle></CardHeader>
        <Table>
          <TableHeader><TableRow className="hover:bg-transparent"><TableHead /><TableHead>Batch · bin</TableHead><TableHead>Picked</TableHead><TableHead>Already dispatched</TableHead><TableHead>In other drafts</TableHead><TableHead>Dispatch now</TableHead></TableRow></TableHeader>
          <TableBody>
            {rows.map((r) => {
              const p = picks[r.picking_line_id]
              return (
                <TableRow key={r.picking_line_id} className="align-top">
                  <TableCell><Checkbox checked={p.include} onCheckedChange={(v) => set(r.picking_line_id, { include: v === true })} aria-label={`Include ${r.batch.batch_code}`} /></TableCell>
                  <TableCell><span className="font-mono text-[13px]">{r.batch.batch_code}</span><div className="text-xs text-muted-foreground">{r.batch.product.name} · {r.batch.grade.name} · <span className="font-mono">{r.location.full_code}</span> · {r.picking_number} · order line {r.order_line_no}</div></TableCell>
                  <TableCell><UnitCell q={{ crates: r.batch.tracks_crates ? r.picked_crates : null, kg: r.batch.tracks_kg ? r.picked_kg : null }} /></TableCell>
                  <TableCell><UnitCell q={{ crates: r.batch.tracks_crates ? r.dispatched_crates : null, kg: r.batch.tracks_kg ? r.dispatched_kg : null }} /></TableCell>
                  <TableCell><UnitCell q={{ crates: r.batch.tracks_crates ? r.in_open_dispatch_crates : null, kg: r.batch.tracks_kg ? r.in_open_dispatch_kg : null }} /></TableCell>
                  <TableCell>
                    <div className="flex gap-1">
                      {r.batch.tracks_crates ? <Input aria-label={`Crates ${r.batch.batch_code}`} className="tabular w-20" inputMode="numeric" value={p.crates} disabled={!p.include} onChange={(e) => set(r.picking_line_id, { crates: e.target.value })} /> : null}
                      {r.batch.tracks_kg ? <Input aria-label={`Kg ${r.batch.batch_code}`} className="tabular w-28" inputMode="decimal" value={p.kg} disabled={!p.include} onChange={(e) => set(r.picking_line_id, { kg: e.target.value })} /> : null}
                    </div>
                  </TableCell>
                </TableRow>
              )
            })}
          </TableBody>
        </Table>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-sm">Transport (optional)</CardTitle></CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="flex flex-col gap-1"><Label htmlFor="veh">Vehicle no.</Label><Input id="veh" value={vehicle} onChange={(e) => setVehicle(e.target.value)} /></div>
          <div className="flex flex-col gap-1"><Label htmlFor="drv">Driver</Label><Input id="drv" value={driver} onChange={(e) => setDriver(e.target.value)} /></div>
          <div className="flex flex-col gap-1"><Label htmlFor="ph">Driver phone</Label><Input id="ph" value={phone} onChange={(e) => setPhone(e.target.value)} /></div>
          <div className="flex flex-col gap-1"><Label htmlFor="ref">Reference</Label><Input id="ref" value={reference} onChange={(e) => setReference(e.target.value)} /></div>
          <div className="flex flex-col gap-1 sm:col-span-2 lg:col-span-4"><Label htmlFor="dn">Notes</Label><Textarea id="dn" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
        </CardContent>
      </Card>
      {err ? <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">{err}</p> : null}
      <div className="flex justify-end"><Button disabled={create.isPending} onClick={() => void submit()}>{create.isPending ? <Loader2 className="animate-spin" /> : <Truck />} Create draft dispatch</Button></div>
    </div>
  )
}

export function DispatchDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const q = useQuery({ queryKey: ['/dispatches', id], queryFn: ({ signal }) => api.get<DispatchDoc>(`/dispatches/${id}`, undefined, signal) })
  const act = useDocActions<DispatchDoc>(`/dispatches/${id}`, ORDER_INVALIDATE)
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const d = q.data
  const can = (a: string) => d.actions.includes(a)
  const qty = `${formatCrates(d.total_crates)} · ${formatKg(d.total_kg)}`
  return (
    <>
      <PageHeader title={d.dispatch_number} description={`${d.order_number} → ${d.customer.name} · ${qty}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => navigate(-1)}><ArrowLeft /> Back</Button>
            {can('ready') ? <Button variant="outline" onClick={() => act.ask('ready', `Mark ${d.dispatch_number} ready?`, 'Loading is complete and the dispatch can be confirmed.', 'Ready', 'Marked ready')}><CheckCheck /> Ready for dispatch</Button> : null}
            {can('confirm') ? <Button onClick={() => act.ask('confirm', `Confirm dispatch of ${qty}?`, `The goods leave ${d.warehouse.code}: stock is deducted from each bin (crates and kg separately) and the order's reservations are consumed. This cannot be undone.`, 'Confirm dispatch', 'Dispatched', { destructive: true })}><Truck /> Confirm dispatch</Button> : null}
            {can('cancel') ? <Button variant="outline" onClick={() => act.askReason('cancel', `Cancel ${d.dispatch_number}?`, 'The picked stock stays reserved for the order and can go on another dispatch.', 'Cancel dispatch', 'Dispatch cancelled', { destructive: true })}><Ban /> Cancel</Button> : null}
          </div>
        } />
      {d.status === 'DISPATCHED' ? <Banner tone="info">Dispatched {formatDateTime(d.dispatched_at)} by {d.dispatched_by?.full_name}. Stock was deducted through the inventory ledger (entries below).</Banner> : null}
      {d.status === 'CANCELLED' ? <Banner tone="danger">Cancelled by {d.cancelled_by?.full_name}: {d.cancel_reason}</Banner> : null}
      <div className="grid gap-4 xl:grid-cols-[1fr_20rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
                <Meta label="Status"><SalesStatusBadge status={d.status} /></Meta>
                <Meta label="Order"><Link className="font-mono text-primary hover:underline" to={`/sales-orders/${d.order_id}`}>{d.order_number}</Link></Meta>
                <Meta label="Customer">{d.customer.name}</Meta>
                <Meta label="Warehouse">{d.warehouse.code}</Meta>
                <Meta label="Vehicle">{d.vehicle_no ?? '—'}</Meta>
                <Meta label="Driver">{d.driver_name ? `${d.driver_name}${d.driver_phone ? ` · ${d.driver_phone}` : ''}` : '—'}</Meta>
                <Meta label="Reference">{d.reference ?? '—'}</Meta>
                <Meta label="Total">{qty}</Meta>
                {d.notes ? <Meta label="Notes" className="col-span-2 md:col-span-4"><span className="font-normal whitespace-pre-wrap">{d.notes}</span></Meta> : null}
              </dl>
            </CardContent>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-3"><CardTitle className="text-sm">Lines (batch-level)</CardTitle></CardHeader>
            <Table>
              <TableHeader><TableRow className="hover:bg-transparent"><TableHead>#</TableHead><TableHead>Batch · bin</TableHead><TableHead>Order line</TableHead><TableHead>Picked</TableHead><TableHead>Dispatched</TableHead></TableRow></TableHeader>
              <TableBody>
                {d.lines.map((l) => (
                  <TableRow key={l.id} className="align-top">
                    <TableCell className="tabular">{l.line_no}</TableCell>
                    <TableCell><Link className="font-mono text-[13px] text-primary hover:underline" to={`/traceability/batches/${l.batch.id}`}>{l.batch.batch_code}</Link><div className="text-xs text-muted-foreground">{l.batch.product.name} · {l.batch.grade.name} · <span className="font-mono">{l.location.full_code}</span></div></TableCell>
                    <TableCell className="tabular">{l.order_line_no}</TableCell>
                    <TableCell><UnitCell q={{ crates: l.batch.tracks_crates ? l.picked_crates : null, kg: l.batch.tracks_kg ? l.picked_kg : null }} /></TableCell>
                    <TableCell><UnitCell q={{ crates: l.batch.tracks_crates ? l.crates : null, kg: l.batch.tracks_kg ? l.kg : null }} tone="font-medium" /></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Card>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="border-b py-3"><CardTitle className="text-sm">Ledger entries</CardTitle></CardHeader>
            <MovementsTable rows={d.movements} empty="No stock has left yet." />
          </Card>
        </div>
        <Card>
          <CardHeader><CardTitle className="text-base">History</CardTitle></CardHeader>
          <CardContent>
            <Trail steps={[
              { label: 'Created', who: d.created_by, at: d.created_at },
              { label: 'Ready', who: d.ready_by, at: d.ready_at },
              { label: 'Dispatched', who: d.dispatched_by, at: d.dispatched_at },
              { label: 'Cancelled', who: d.cancelled_by, at: d.cancelled_at, note: d.cancel_reason },
            ]} />
          </CardContent>
        </Card>
      </div>
      {act.dialogs}
    </>
  )
}
