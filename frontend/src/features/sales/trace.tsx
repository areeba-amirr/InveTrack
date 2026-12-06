import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Factory, FileCheck2, Layers, PackageCheck, ShoppingCart, Truck, UserRound, Warehouse } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'

import { type Column, DataTable, Pagination } from '@/components/data/DataTable'
import { ListToolbar, SearchInput } from '@/components/data/ListToolbar'
import { AccessDenied, ErrorState } from '@/components/data/states'
import { Qty } from '@/components/inventory/common'
import { PageHeader } from '@/components/PageHeader'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList } from '@/lib/api/hooks'
import type { BatchTrace, TraceRow } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate, formatDateTime } from '@/lib/format'

import { MovementsTable } from '../inventory/movements'

export function TraceabilityPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const [page, setPage] = useState(1)
  const list = useList<TraceRow>('/traceability', { q, page, page_size: 50 }, can('traceability.read'))
  if (!can('traceability.read')) return (<><PageHeader title="Customer traceability" /><AccessDenied /></>)
  const cols: Column<TraceRow>[] = [
    { key: 'cust', header: 'Customer', cell: (r) => <div><div className="font-medium">{r.customer.name}</div><div className="text-xs text-muted-foreground">{formatDateTime(r.dispatched_at)}</div></div> },
    { key: 'docs', header: 'Order · dispatch', cell: (r) => <div className="font-mono text-[13px]"><Link className="text-primary hover:underline" to={`/sales-orders/${r.order_id}`}>{r.order_number}</Link><div><Link className="text-primary hover:underline" to={`/dispatches/${r.dispatch_id}`}>{r.dispatch_number}</Link></div></div> },
    { key: 'batch', header: 'Batch', cell: (r) => <div><Link className="font-mono text-[13px] text-primary hover:underline" to={`/traceability/batches/${r.batch.id}`}>{r.batch.batch_code}</Link><div className="text-xs text-muted-foreground">{r.batch.product.name} · {r.batch.grade.name}</div></div> },
    { key: 'qty', header: 'Delivered', cell: (r) => <Qty crates={r.batch.tracks_crates ? r.crates : null} kg={r.batch.tracks_kg ? r.kg : null} /> },
    { key: 'src', header: 'Source', cell: (r) => <div className="text-xs"><div>{r.supplier.name}</div><div className="font-mono text-muted-foreground">{r.po_number} · {r.grn_number}</div><div className="text-muted-foreground">received {formatBusinessDate(r.received_date)}</div></div>, hideBelow: 'md' },
  ]
  return (
    <>
      <PageHeader title="Customer traceability" description="Every confirmed delivery, linked back to its supplier, purchase order, receiving note, inspection and batch. Only stored links are shown; nothing is inferred." />
      <Card className="gap-0 overflow-hidden py-0">
        <ListToolbar><SearchInput value={q} onChange={(v) => { setParams(v ? { q: v } : {}); setPage(1) }} placeholder="Customer, order, dispatch, batch, product or GRN" /></ListToolbar>
        <DataTable columns={cols} rows={list.data?.items} rowKey={(r) => r.dispatch_line_id} isLoading={list.isPending} error={list.error} onRetry={() => void list.refetch()} empty={{ title: 'No confirmed deliveries match' }} />
        {list.data && list.data.total > 0 ? <Pagination page={page} pageSize={50} total={list.data.total} onPage={setPage} /> : null}
      </Card>
    </>
  )
}

function Step({ icon: Icon, label, children }: { icon: typeof Factory; label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-36 flex-1 flex-col gap-1 rounded-md border p-3">
      <span className="flex items-center gap-1.5 text-xs text-muted-foreground"><Icon className="size-3.5" /> {label}</span>
      <div className="text-sm">{children}</div>
    </div>
  )
}

export function BatchTracePage() {
  const { id } = useParams()
  const { can } = useAuth()
  const q = useQuery({ queryKey: ['/traceability/batches', id], queryFn: ({ signal }) => api.get<BatchTrace>(`/traceability/batches/${id}`, undefined, signal), enabled: can('traceability.read') })
  if (!can('traceability.read')) return (<><PageHeader title="Batch traceability" /><AccessDenied /></>)
  if (q.error) return <ErrorState error={q.error} />
  if (!q.data) return <Skeleton className="h-96 w-full" />
  const t = q.data
  const s = t.source
  const tc = t.batch.tracks_crates
  const tk = t.batch.tracks_kg
  const customers = [...new Map(t.dispatches.map((d) => [d.customer.id, d.customer])).values()]
  const arrow = <ArrowRight className="hidden size-4 shrink-0 self-center text-muted-foreground lg:block" />
  return (
    <>
      <PageHeader title={`Trace · ${t.batch.batch_code}`} description={`${t.batch.product.name} · ${t.batch.grade.name}`} />
      <Card className="mb-4">
        <CardContent className="flex flex-col gap-2 lg:flex-row">
          <Step icon={Factory} label="Supplier">{s.supplier.name}</Step>{arrow}
          <Step icon={ShoppingCart} label="Purchase order"><span className="font-mono">{s.po_number}</span></Step>{arrow}
          <Step icon={PackageCheck} label="Receiving (GRN)"><Link className="font-mono text-primary hover:underline" to={`/receiving/${s.grn_id}`}>{s.grn_number}</Link><div className="text-xs text-muted-foreground">{formatDateTime(s.received_at)}</div></Step>{arrow}
          <Step icon={FileCheck2} label="Inspection"><Link className="font-mono text-primary hover:underline" to={`/quality/inspections/${s.inspection_id}`}>{s.inspection_number}</Link></Step>{arrow}
          <Step icon={Layers} label="Batch"><Link className="font-mono text-primary hover:underline" to={`/inventory/batches/${t.batch.id}`}>{t.batch.batch_code}</Link><Qty crates={tc ? s.initial_crates : null} kg={tk ? s.initial_kg : null} /></Step>{arrow}
          <Step icon={Warehouse} label="Received at">{s.received_warehouse.code}</Step>{arrow}
          <Step icon={Truck} label="Dispatched"><Qty crates={tc ? t.dispatched_crates : null} kg={tk ? t.dispatched_kg : null} /><div className="text-xs text-muted-foreground">{t.dispatches.length} delivery line(s)</div></Step>{arrow}
          <Step icon={UserRound} label="Customers">{customers.length ? customers.map((c) => <div key={c.id}>{c.name}</div>) : <span className="text-muted-foreground">None yet</span>}</Step>
        </CardContent>
      </Card>
      <Card className="mb-4 gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Deliveries</CardTitle></CardHeader>
        {t.dispatches.length === 0 ? <p className="p-4 text-sm text-muted-foreground">This batch has not been dispatched to any customer.</p> : (
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Date</TableHead><TableHead>Customer</TableHead><TableHead>Order · dispatch</TableHead><TableHead>From</TableHead><TableHead>Quantity</TableHead></TableRow></TableHeader>
            <TableBody>
              {t.dispatches.map((d) => (
                <TableRow key={d.dispatch_line_id}>
                  <TableCell className="tabular text-xs">{formatDateTime(d.dispatched_at)}</TableCell>
                  <TableCell>{d.customer.name}</TableCell>
                  <TableCell className="font-mono text-[13px]"><Link className="text-primary hover:underline" to={`/sales-orders/${d.order_id}`}>{d.order_number}</Link> · <Link className="text-primary hover:underline" to={`/dispatches/${d.dispatch_id}`}>{d.dispatch_number}</Link></TableCell>
                  <TableCell className="font-mono text-xs">{d.warehouse.code}/{d.location.full_code}</TableCell>
                  <TableCell><Qty crates={tc ? d.crates : null} kg={tk ? d.kg : null} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Card>
      <Card className="mb-4 gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Still on hand</CardTitle></CardHeader>
        {t.on_hand.length === 0 ? <p className="p-4 text-sm text-muted-foreground">Nothing left in any location.</p> : (
          <Table>
            <TableBody>
              {t.on_hand.map((b) => <TableRow key={b.id}><TableCell className="font-mono text-[13px]">{b.warehouse.code}/{b.location.full_code}</TableCell><TableCell><Qty crates={tc ? b.crates : null} kg={tk ? b.kg : null} /></TableCell><TableCell className="text-xs text-muted-foreground">{b.reserved_crates || Number(b.reserved_kg) ? `reserved ${b.reserved_crates} cr / ${b.reserved_kg} kg` : ''}</TableCell></TableRow>)}
            </TableBody>
          </Table>
        )}
      </Card>
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Stock movements (complete history)</CardTitle></CardHeader>
        <CardContent className="p-0"><MovementsTable rows={t.movements} empty="No movements." /></CardContent>
      </Card>
    </>
  )
}
