import { useQuery } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import { Pagination } from '@/components/data/DataTable'
import { AccessDenied, EmptyState, ErrorState } from '@/components/data/states'
import { ChartCard, InsightFilterBar, QtyText, Refreshed, UnitToggle } from '@/components/insight/common'
import { PageHeader } from '@/components/PageHeader'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import type { DistRow, Distribution, ExpiryClass, ExpiryMonitor, MovementAnalytics, Valuation } from '@/lib/api/types'
import { useAuth } from '@/lib/auth/auth-context'
import { formatBusinessDate } from '@/lib/format'
import { ANY, dateRangeError, EXPIRY_LABEL, MOVEMENT_SERIES, toQuery, type Unit, unitValue, useInsightFilters } from '@/lib/insight'
import { formatCrates, formatKg } from '@/lib/qty'
import { cn } from '@/lib/utils'

function DistTable({ title, rows }: { title: string; rows: DistRow[] }) {
  return (
    <Card className="gap-0 overflow-hidden py-0">
      <CardHeader className="border-b py-3"><CardTitle className="text-sm">{title}</CardTitle></CardHeader>
      {rows.length === 0 ? <p className="p-4 text-sm text-muted-foreground">No stock.</p> : (
        <Table>
          <TableHeader><TableRow className="hover:bg-transparent"><TableHead>{title.replace('By ', '')}</TableHead><TableHead className="text-right">Saleable</TableHead><TableHead className="hidden text-right sm:table-cell">Reserved</TableHead><TableHead className="text-right">Expired</TableHead><TableHead className="text-right">Quarantine</TableHead></TableRow></TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.key}>
                <TableCell><span className="font-medium">{r.label}</span>{r.sub_label ? <div className="text-xs text-muted-foreground">{r.sub_label}</div> : null}</TableCell>
                {[r.saleable, r.reserved, r.expired, r.quarantine].map((q, i) => <TableCell key={i} className={cn('tabular text-right text-xs', i === 1 && 'hidden sm:table-cell')}>{formatKg(q.kg)}<div className="text-muted-foreground">{formatCrates(q.crates)}</div></TableCell>)}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </Card>
  )
}

export function AnalyticsPage() {
  const { can } = useAuth()
  const { f, set } = useInsightFilters()
  const [unit, setUnit] = useState<Unit>('kg')
  const [gran, setGran] = useState<'day' | 'week' | 'month'>('day')
  const q = toQuery(f)
  const ok = can('analytics.read') && !dateRangeError(f)
  const dist = useQuery({ queryKey: ['/dashboard/inventory', q], queryFn: ({ signal }) => api.get<Distribution>('/dashboard/inventory', q, signal), enabled: ok })
  const moves = useQuery({ queryKey: ['/dashboard/movements', q, gran], queryFn: ({ signal }) => api.get<MovementAnalytics>('/dashboard/movements', { ...q, granularity: gran }, signal), enabled: ok })
  const val = useQuery({ queryKey: ['/analytics/valuation', q], queryFn: ({ signal }) => api.get<Valuation>('/analytics/valuation', q, signal), enabled: ok })
  if (!can('analytics.read')) return (<><PageHeader title="Inventory analytics" /><AccessDenied /></>)
  const err = dist.error ?? moves.error ?? val.error
  const t = moves.data?.totals
  return (
    <>
      <PageHeader title="Inventory analytics" description="Distribution, movement trends and valuation from the stock ledger and balances. Read-only." actions={<Refreshed at={dist.data?.generated_at} onRefresh={() => { void dist.refetch(); void moves.refetch(); void val.refetch() }} busy={dist.isFetching} />} />
      <Card className="mb-4 py-3"><CardContent className="px-3"><InsightFilterBar f={f} set={set} /></CardContent></Card>
      {err ? <ErrorState error={err} /> : null}
      <ChartCard title={`Movements per ${gran} (${unit})`} actions={
        <div className="flex items-center gap-2">
          <Select value={gran} onValueChange={(v) => setGran(v as typeof gran)}>
            <SelectTrigger className="h-7 w-24 text-xs" aria-label="Period"><SelectValue /></SelectTrigger>
            <SelectContent><SelectItem value="day">Day</SelectItem><SelectItem value="week">Week</SelectItem><SelectItem value="month">Month</SelectItem></SelectContent>
          </Select>
          <UnitToggle unit={unit} onChange={setUnit} />
        </div>
      } empty={!moves.data?.points.length}>
        <div className="h-72">
          <ResponsiveContainer>
            <BarChart data={(moves.data?.points ?? []).map((p) => ({ period: p.period_start, ...Object.fromEntries(MOVEMENT_SERIES.map((m) => [m.key, unitValue(p[m.key], unit)])) }))}>
              <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
              <XAxis dataKey="period" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} />
              <Tooltip />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              {MOVEMENT_SERIES.map((m) => <Bar key={m.key} dataKey={m.key} name={m.label} fill={m.color} />)}
            </BarChart>
          </ResponsiveContainer>
        </div>
      </ChartCard>
      {t && moves.data ? (
        <Card className="my-4 gap-0 overflow-hidden py-0">
          <CardHeader className="border-b py-3"><CardTitle className="text-sm">Totals {formatBusinessDate(moves.data.period.date_from)} – {formatBusinessDate(moves.data.period.date_to)}</CardTitle></CardHeader>
          <Table>
            <TableBody>
              {MOVEMENT_SERIES.map((m) => <TableRow key={m.key}><TableCell>{m.label}</TableCell><TableCell className="text-right"><QtyText q={t[m.key]} /></TableCell></TableRow>)}
            </TableBody>
          </Table>
          <p className="border-t px-4 py-2 text-xs text-muted-foreground">“Received” is quantity verified on goods receiving notes (it becomes stock only after inspection and putaway). Internal transfers move stock between locations and are not counted as stock in or out.</p>
        </Card>
      ) : null}
      <div className="mb-4 grid gap-4 xl:grid-cols-2">
        {dist.data ? (
          <>
            <DistTable title="By product" rows={dist.data.by_product} />
            <DistTable title="By grade" rows={dist.data.by_grade} />
            <DistTable title="By warehouse" rows={dist.data.by_warehouse} />
            <DistTable title="By storage zone" rows={dist.data.by_location} />
          </>
        ) : <Skeleton className="h-64 w-full xl:col-span-2" />}
      </div>
      <Card className="gap-0 overflow-hidden py-0">
        <CardHeader className="border-b py-3"><CardTitle className="text-sm">Inventory valuation</CardTitle></CardHeader>
        {!val.data ? <Skeleton className="h-32 w-full" /> : (
          <CardContent className="flex flex-col gap-3 py-4">
            {val.data.warning ? <p className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm"><AlertTriangle className="mt-0.5 size-4 shrink-0" />{val.data.warning}</p> : null}
            <div className="flex flex-wrap gap-6">
              <div><div className="text-xs text-muted-foreground">Value of priced stock</div><div className="tabular text-2xl font-semibold">{Number(val.data.value).toLocaleString('en-US', { minimumFractionDigits: 2 })}</div><div className="text-xs text-muted-foreground">{val.data.currency_note}</div></div>
              <div><div className="text-xs text-muted-foreground">Priced / on hand</div><div className="tabular text-sm">{formatKg(val.data.priced.kg)} of {formatKg(val.data.on_hand.kg)} ({val.data.coverage_kg_pct ?? '—'} %)</div><div className="tabular text-sm">{formatCrates(val.data.priced.crates)} of {formatCrates(val.data.on_hand.crates)} ({val.data.coverage_crates_pct ?? '—'} %)</div></div>
            </div>
            <p className="text-xs text-muted-foreground">{val.data.basis} No price is assumed for unpriced stock.</p>
            {val.data.by_product.length ? (
              <Table>
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Product</TableHead><TableHead className="text-right">Value</TableHead><TableHead className="text-right">Priced</TableHead><TableHead className="text-right">On hand</TableHead></TableRow></TableHeader>
                <TableBody>{val.data.by_product.map((r) => <TableRow key={r.key}><TableCell>{r.label}</TableCell><TableCell className="tabular text-right">{Number(r.value).toLocaleString('en-US', { minimumFractionDigits: 2 })}</TableCell><TableCell className="text-right text-xs"><QtyText q={r.priced} /></TableCell><TableCell className="text-right text-xs"><QtyText q={r.on_hand} /></TableCell></TableRow>)}</TableBody>
              </Table>
            ) : null}
          </CardContent>
        )}
      </Card>
    </>
  )
}

const CLASS_TONE: Partial<Record<ExpiryClass, string>> = { EXPIRED: 'text-destructive', ESTIMATE_PASSED: 'text-warning-foreground dark:text-warning', WITHIN_1: 'text-destructive', WITHIN_3: 'text-warning-foreground dark:text-warning' }

export function ExpiryPage() {
  const { can } = useAuth()
  const [params, setParams] = useSearchParams()
  const cls = (params.get('class') as ExpiryClass | null) ?? ANY
  const { f, set } = useInsightFilters()
  const [page, setPage] = useState(1)
  const q = toQuery(f)
  const ex = useQuery({
    queryKey: ['/analytics/expiry', q, cls, page],
    queryFn: ({ signal }) => api.get<ExpiryMonitor>('/analytics/expiry', { ...q, expiry_class: cls === ANY ? undefined : cls, page, page_size: 50 }, signal),
    enabled: can('analytics.read'),
  })
  if (!can('analytics.read')) return (<><PageHeader title="Expiry monitoring" /><AccessDenied /></>)
  const d = ex.data
  return (
    <>
      <PageHeader title="Expiry monitoring" description="Accepted batches with stock, by expiry. The supplier's best-before is used when known; otherwise the shelf-life estimate, always labelled. Nothing is changed or written off automatically." actions={<Refreshed at={d?.generated_at} onRefresh={() => void ex.refetch()} busy={ex.isFetching} />} />
      <Card className="mb-4 py-3"><CardContent className="px-3"><InsightFilterBar f={f} set={(p) => { set(p); setPage(1) }} show={['warehouse', 'product', 'grade']} /></CardContent></Card>
      {ex.error ? <ErrorState error={ex.error} /> : !d ? <Skeleton className="h-96 w-full" /> : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-8">
            {d.classes.map((c) => (
              <button key={c.expiry_class} type="button" onClick={() => { setParams(cls === c.expiry_class ? {} : { class: c.expiry_class }); setPage(1) }}
                className={cn('rounded-md border p-3 text-left transition-colors hover:bg-muted/40', cls === c.expiry_class && 'border-primary bg-primary/5')}>
                <div className="text-xs text-muted-foreground">{EXPIRY_LABEL[c.expiry_class]}</div>
                <div className={cn('tabular text-xl font-semibold', CLASS_TONE[c.expiry_class])}>{c.batches}</div>
                <div className="tabular text-xs">{formatKg(c.on_hand.kg)} · {formatCrates(c.on_hand.crates)}</div>
              </button>
            ))}
          </div>
          <Card className="gap-0 overflow-hidden py-0">
            <CardHeader className="flex flex-row items-center justify-between border-b py-3"><CardTitle className="text-sm">{cls === ANY ? 'All batches (most urgent first)' : EXPIRY_LABEL[cls as ExpiryClass]}</CardTitle><span className="text-xs text-muted-foreground">Business date {formatBusinessDate(d.business_date)}</span></CardHeader>
            {d.rows.length === 0 ? <EmptyState title="No batches in this class" /> : (
              <Table>
                <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Batch</TableHead><TableHead>Expiry</TableHead><TableHead>Class</TableHead><TableHead className="text-right">On hand</TableHead><TableHead className="hidden text-right md:table-cell">Reserved</TableHead><TableHead className="hidden md:table-cell">Received</TableHead></TableRow></TableHeader>
                <TableBody>
                  {d.rows.map((r) => (
                    <TableRow key={r.batch_id}>
                      <TableCell><Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${r.batch_id}`}>{r.batch_code}</Link><div className="text-xs text-muted-foreground">{r.product.name} · {r.grade.name} · {r.warehouse.code}</div></TableCell>
                      <TableCell className="text-xs"><div className="tabular font-medium">{formatBusinessDate(r.expiry_date) ?? '—'}{r.basis === 'ESTIMATED_EXPIRY' ? ' (est.)' : ''}</div><div className="text-muted-foreground">{r.basis === 'BEST_BEFORE' ? 'Supplier best-before' : r.basis === 'ESTIMATED_EXPIRY' ? 'Shelf-life estimate' : 'No date'}{r.days_left !== null ? ` · ${r.days_left} day(s)` : ''}</div></TableCell>
                      <TableCell className={cn('text-xs', CLASS_TONE[r.expiry_class])}>{EXPIRY_LABEL[r.expiry_class]}</TableCell>
                      <TableCell className="text-right text-xs"><QtyText q={r.on_hand} /></TableCell>
                      <TableCell className="hidden text-right text-xs md:table-cell"><QtyText q={r.reserved} /></TableCell>
                      <TableCell className="tabular hidden text-xs md:table-cell">{formatBusinessDate(r.received_date)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            {d.total > 0 ? <Pagination page={page} pageSize={50} total={d.total} onPage={setPage} /> : null}
          </Card>
          <p className="mt-2 text-xs text-muted-foreground">Expired stock is excluded from saleable and available stock. “Estimate passed” batches have no supplier date; they remain allocatable but are flagged.</p>
        </>
      )}
    </>
  )
}
