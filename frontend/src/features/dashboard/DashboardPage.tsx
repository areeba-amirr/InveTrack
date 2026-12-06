import { useQuery } from '@tanstack/react-query'
import { BellRing, ClipboardList, ShoppingCart } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { AccessDenied, ErrorState } from '@/components/data/states'
import { AlertStatusBadge, ChartCard, InsightFilterBar, KpiCard, Refreshed, SeverityBadge, UnitToggle } from '@/components/insight/common'
import { PageHeader } from '@/components/PageHeader'
import { SalesStatusBadge } from '@/components/sales/common'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useList } from '@/lib/api/hooks'
import type { AlertItem, Aging, DashboardSummary, Distribution, ExpiryMonitor, MovementAnalytics, OrderListItem, PurchaseOrder } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate } from '@/lib/format'
import { dateRangeError, EXPIRY_LABEL, useStaleAlertEvaluation, MOVEMENT_SERIES, toQuery, type Unit, unitValue, useInsightFilters } from '@/lib/insight'
import { formatCrates, formatKg } from '@/lib/qty'

import { SystemStatus } from './SystemStatus'

const REFRESH_MS = 60_000

export function DashboardPage() {
  const { can } = useAuth()
  const { f, set } = useInsightFilters()
  const [unit, setUnit] = useState<Unit>('kg')
  const ok = can('dashboard.read') && !dateRangeError(f)
  const q = toQuery(f)
  const opts = { enabled: ok, refetchInterval: REFRESH_MS }
  const summary = useQuery({ queryKey: ['/dashboard/summary', q], queryFn: ({ signal }) => api.get<DashboardSummary>('/dashboard/summary', q, signal), ...opts })
  const dist = useQuery({ queryKey: ['/dashboard/inventory', q], queryFn: ({ signal }) => api.get<Distribution>('/dashboard/inventory', q, signal), ...opts })
  const moves = useQuery({ queryKey: ['/dashboard/movements', q], queryFn: ({ signal }) => api.get<MovementAnalytics>('/dashboard/movements', { ...q, granularity: 'day' }, signal), ...opts })
  const aging = useQuery({ queryKey: ['/dashboard/aging', q], queryFn: ({ signal }) => api.get<Aging>('/dashboard/aging', q, signal), ...opts })
  const expiry = useQuery({ queryKey: ['/dashboard/expiry', q], queryFn: ({ signal }) => api.get<ExpiryMonitor>('/dashboard/expiry', q, signal), ...opts })
  const alerts = useList<AlertItem>('/alerts', { status: ['ACTIVE', 'ACKNOWLEDGED'], warehouse_id: q.warehouse_id, page_size: 6 }, can('alerts.read'))
  const pos = useList<PurchaseOrder>('/purchase-orders', { warehouse_id: q.warehouse_id, sort: '-created_at', page_size: 5 }, can('purchase_orders.read'))
  const sos = useList<OrderListItem>('/sales-orders', { warehouse_id: q.warehouse_id, page_size: 5 }, can('sales_orders.read'))
  useStaleAlertEvaluation(can('alerts.read'))

  if (!can('dashboard.read')) return (<><PageHeader title="Dashboard" /><div className="grid gap-6 lg:grid-cols-[1fr_22rem]"><AccessDenied /><SystemStatus /></div></>)
  const s = summary.data
  const refresh = () => { void summary.refetch(); void dist.refetch(); void moves.refetch(); void aging.refetch(); void expiry.refetch(); void alerts.refetch() }
  const busy = summary.isFetching || dist.isFetching
  return (
    <>
      <PageHeader title="Operations dashboard" description="Stock figures are a live snapshot; flows (put away, dispatched, wastage) cover the date range, default the last 30 days. Crates and kg are always separate."
        actions={<Refreshed at={s?.generated_at} onRefresh={refresh} busy={busy} />} />
      <Card className="mb-4 py-3"><CardContent className="px-3"><InsightFilterBar f={f} set={set} /></CardContent></Card>
      {summary.error ? <ErrorState error={summary.error} onRetry={() => void summary.refetch()} /> : !s ? <Skeleton className="h-64 w-full" /> : (
        <>
          <section aria-label="Stock" className="mb-3 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
            <KpiCard label="Saleable (physical)" q={s.stock.saleable} tone="success" hint="Accepted, in bins, not expired" to="/inventory/overview" />
            <KpiCard label="Reserved" q={s.stock.reserved} hint="Set aside for orders" to="/reservations" />
            <KpiCard label="Available" q={s.stock.available} tone="success" hint="Saleable − reserved" to="/availability" />
            <KpiCard label="Quarantine" q={s.stock.quarantine} tone="danger" hint="Rejected, never saleable" to="/inventory/quarantine" />
            <KpiCard label="Expired" q={s.stock.expired} tone="danger" hint="Best-before passed" to="/expiry" />
            <KpiCard label="Pending putaway" q={s.stock.pending_putaway} hint="Not stock yet" to="/putaway" />
            <KpiCard label={`Wastage (${formatBusinessDate(s.flows.period.date_from)} – ${formatBusinessDate(s.flows.period.date_to)})`} q={s.flows.wastage} tone="danger" to="/wastage" />
          </section>
          <section aria-label="Work" className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
            <KpiCard label="Active batches" count={s.batches.active} hint="With stock on hand" to="/batches" />
            <KpiCard label="Expiring soon" count={s.batches.expiring_soon} tone="warning" hint={`Within ${s.batches.expiring_window_days} days`} to="/expiry" />
            <KpiCard label="Expired batches" count={s.batches.expired} tone="danger" hint={s.batches.estimate_passed ? `+${s.batches.estimate_passed} estimate passed` : 'Actual best-before'} to="/expiry" />
            <KpiCard label="Active POs" count={s.documents.active_purchase_orders} to="/purchase-orders" />
            <KpiCard label="Pending GRNs" count={s.documents.pending_grns} hint="Draft or submitted" to="/receiving" />
            <KpiCard label="Active sales orders" count={s.documents.active_sales_orders} to="/sales-orders" />
            <KpiCard label="Open reservations" count={s.documents.pending_reservations} hint={`${formatKg(s.documents.reserved_qty.kg)} · ${formatCrates(s.documents.reserved_qty.crates)}`} to="/reservations" />
            <KpiCard label="Pending dispatches" count={s.documents.pending_dispatches} hint={`Picked, not shipped: ${formatKg(s.documents.picked_not_dispatched.kg)}`} to="/dispatches" />
          </section>
        </>
      )}
      <div className="mb-4 grid gap-4 xl:grid-cols-2">
        <ChartCard title={`Stock movements per day (${unit})`} actions={<UnitToggle unit={unit} onChange={setUnit} />} empty={!moves.data?.points.length}>
          <div className="h-64">
            <ResponsiveContainer>
              <LineChart data={(moves.data?.points ?? []).map((p) => ({ day: p.period_start, ...Object.fromEntries(MOVEMENT_SERIES.map((m) => [m.key, unitValue(p[m.key], unit)])) }))}>
                <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
                <XAxis dataKey="day" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                {MOVEMENT_SERIES.filter((m) => m.key !== 'received').map((m) => <Line key={m.key} type="monotone" dataKey={m.key} name={m.label} stroke={m.color} dot={false} />)}
              </LineChart>
            </ResponsiveContainer>
          </div>
          <p className="px-2 text-xs text-muted-foreground">Internal transfers are shown separately; they are never stock in or out.</p>
        </ChartCard>
        <ChartCard title={`Stock by grade (${unit})`} empty={!dist.data?.by_grade.length}>
          <div className="h-64">
            <ResponsiveContainer>
              <BarChart data={(dist.data?.by_grade ?? []).map((r) => ({ name: r.label, Saleable: unitValue(r.saleable, unit), Expired: unitValue(r.expired, unit), Quarantine: unitValue(r.quarantine, unit) }))}>
                <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
                <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="Saleable" stackId="a" fill="var(--chart-2)" />
                <Bar dataKey="Expired" stackId="a" fill="var(--chart-5)" />
                <Bar dataKey="Quarantine" stackId="a" fill="var(--destructive)" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
        <ChartCard title={`Inventory aging (${unit})`} empty={!aging.data}>
          <div className="h-56">
            <ResponsiveContainer>
              <BarChart data={(aging.data?.buckets ?? []).map((b) => ({ name: `${b.bucket} d`, Saleable: unitValue(b.saleable, unit), Expired: unitValue(b.expired, unit), Quarantine: unitValue(b.quarantine, unit) }))}>
                <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
                <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="Saleable" stackId="a" fill="var(--chart-1)" />
                <Bar dataKey="Expired" stackId="a" fill="var(--chart-5)" />
                <Bar dataKey="Quarantine" stackId="a" fill="var(--destructive)" />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="px-2 text-xs text-muted-foreground">Days since received. Age is independent of expiry.</p>
        </ChartCard>
        <ChartCard title="Expiry overview (accepted stock)" empty={!expiry.data}>
          <Table>
            <TableBody>
              {(expiry.data?.classes ?? []).filter((c) => c.batches).map((c) => (
                <TableRow key={c.expiry_class}>
                  <TableCell><Link className="text-primary hover:underline" to={`/expiry?class=${c.expiry_class}`}>{EXPIRY_LABEL[c.expiry_class]}</Link></TableCell>
                  <TableCell className="tabular text-right">{c.batches} batch(es)</TableCell>
                  <TableCell className="tabular text-right text-xs">{formatKg(c.on_hand.kg)} · {formatCrates(c.on_hand.crates)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </ChartCard>
      </div>
      <div className="mb-4 grid gap-4 xl:grid-cols-3">
        <Card className="gap-0 overflow-hidden py-0 xl:col-span-2">
          <CardHeader className="border-b py-3"><CardTitle className="text-sm">Warehouse comparison</CardTitle></CardHeader>
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Warehouse</TableHead><TableHead className="text-right">Saleable</TableHead><TableHead className="text-right">Reserved</TableHead><TableHead className="text-right">Expired</TableHead><TableHead className="text-right">Quarantine</TableHead><TableHead className="text-right">Batches</TableHead></TableRow></TableHeader>
            <TableBody>
              {(dist.data?.by_warehouse ?? []).map((r) => (
                <TableRow key={r.key}>
                  <TableCell className="font-medium">{r.sub_label} <span className="text-xs text-muted-foreground">{r.label}</span></TableCell>
                  {[r.saleable, r.reserved, r.expired, r.quarantine].map((qq, i) => <TableCell key={i} className="tabular text-right text-xs">{formatKg(qq.kg)}<div className="text-muted-foreground">{formatCrates(qq.crates)}</div></TableCell>)}
                  <TableCell className="tabular text-right">{r.batches}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
        <SystemStatus />
      </div>
      <div className="grid gap-4 xl:grid-cols-3">
        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="flex flex-row items-center justify-between border-b py-3"><CardTitle className="flex items-center gap-2 text-sm"><BellRing className="size-4" /> Open alerts</CardTitle><Link className="text-xs text-primary hover:underline" to="/alerts">All alerts</Link></CardHeader>
          {!can('alerts.read') ? <p className="p-4 text-sm text-muted-foreground">No access.</p> : (alerts.data?.items ?? []).length === 0 ? <p className="p-4 text-sm text-muted-foreground">No open alerts.</p> : (
            <ul className="divide-y">{alerts.data!.items.map((a) => <li key={a.id} className="flex items-start justify-between gap-2 px-4 py-2 text-sm"><Link className="hover:underline" to={`/alerts/${a.id}`}>{a.title}</Link><div className="flex shrink-0 gap-1"><SeverityBadge severity={a.severity} /><AlertStatusBadge status={a.status} /></div></li>)}</ul>
          )}
        </Card>
        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-3"><CardTitle className="flex items-center gap-2 text-sm"><ClipboardList className="size-4" /> Recent purchase orders</CardTitle></CardHeader>
          {!can('purchase_orders.read') ? <p className="p-4 text-sm text-muted-foreground">No access.</p> : (
            <ul className="divide-y">{(pos.data?.items ?? []).map((p) => <li key={p.id} className="flex justify-between gap-2 px-4 py-2 text-sm"><Link className="font-mono text-primary hover:underline" to={`/purchase-orders/${p.id}`}>{p.po_number}</Link><span className="text-xs text-muted-foreground">{p.supplier.name} · {p.status.toLowerCase().replaceAll('_', ' ')}</span></li>)}</ul>
          )}
        </Card>
        <Card className="gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-3"><CardTitle className="flex items-center gap-2 text-sm"><ShoppingCart className="size-4" /> Recent sales orders</CardTitle></CardHeader>
          {!can('sales_orders.read') ? <p className="p-4 text-sm text-muted-foreground">No access.</p> : (
            <ul className="divide-y">{(sos.data?.items ?? []).map((o) => <li key={o.id} className="flex items-center justify-between gap-2 px-4 py-2 text-sm"><Link className="font-mono text-primary hover:underline" to={`/sales-orders/${o.id}`}>{o.order_number}</Link><span className="flex items-center gap-2 text-xs text-muted-foreground">{o.customer.name}<SalesStatusBadge status={o.status} /></span></li>)}</ul>
          )}
        </Card>
      </div>
    </>
  )
}
