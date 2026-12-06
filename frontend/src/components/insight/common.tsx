/** Shared UI for dashboard / analytics / alerts / reports (Phase 6). */
import { RefreshCw } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { Pill, type Tone } from '@/components/inventory/common'
import { WarehouseFilter } from '@/components/inventory/stockops'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { useOptions } from '@/lib/api/hooks'
import type { AlertStatus, Grade, Product, Qty6, Severity } from '@/lib/api/types'
import { formatDateTime } from '@/lib/format'
import { ANY, dateRangeError, type InsightFilters, type Unit } from '@/lib/insight'
import { formatCrates, formatKg } from '@/lib/qty'
import { cn } from '@/lib/utils'

const SEV: Record<Severity, Tone> = { CRITICAL: 'danger', HIGH: 'warning', MEDIUM: 'progress', LOW: 'neutral' }
export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Pill label={severity.charAt(0) + severity.slice(1).toLowerCase()} tone={SEV[severity]} />
}

const ST: Record<AlertStatus, [string, Tone]> = { ACTIVE: ['Active', 'danger'], ACKNOWLEDGED: ['Acknowledged', 'warning'], RESOLVED: ['Resolved', 'success'], DISMISSED: ['Dismissed', 'neutral'] }
export function AlertStatusBadge({ status }: { status: AlertStatus }) {
  const [l, t] = ST[status]
  return <Pill label={l} tone={t} />
}

export function QtyText({ q, className }: { q: Qty6; className?: string }) {
  return <span className={cn('tabular', className)}>{formatKg(q.kg)} · {formatCrates(q.crates)}</span>
}

/** KPI card: kg and crates always shown as two separate figures. */
export function KpiCard({ label, q, count, hint, tone, to }: { label: string; q?: Qty6; count?: number; hint?: string; tone?: 'success' | 'danger' | 'warning'; to?: string }) {
  const toneCls = tone === 'success' ? 'text-success' : tone === 'danger' ? 'text-destructive' : tone === 'warning' ? 'text-warning-foreground dark:text-warning' : ''
  const body = (
    <Card className={cn('h-full gap-1 py-3', to && 'transition-colors hover:bg-muted/40')}>
      <CardContent className="flex flex-col gap-0.5 px-4">
        <span className="text-xs font-medium text-muted-foreground">{label}</span>
        {q ? (
          <>
            <span className={cn('tabular text-lg font-semibold', toneCls)}>{formatKg(q.kg)}</span>
            <span className="tabular text-sm">{formatCrates(q.crates)}</span>
          </>
        ) : <span className={cn('tabular text-2xl font-semibold', toneCls)}>{count ?? 0}</span>}
        {hint ? <span className="text-xs text-muted-foreground">{hint}</span> : null}
      </CardContent>
    </Card>
  )
  return to ? <Link to={to}>{body}</Link> : body
}

export function UnitToggle({ unit, onChange }: { unit: Unit; onChange: (u: Unit) => void }) {
  return (
    <div className="inline-flex rounded-md border p-0.5 text-xs" role="group" aria-label="Unit">
      {(['kg', 'crates'] as const).map((u) => (
        <button key={u} type="button" onClick={() => onChange(u)} aria-pressed={unit === u}
          className={cn('rounded px-2 py-0.5', unit === u ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}>{u}</button>
      ))}
    </div>
  )
}

export function ChartCard({ title, children, actions, empty }: { title: string; children: ReactNode; actions?: ReactNode; empty?: boolean }) {
  return (
    <Card className="gap-2 py-4">
      <CardHeader className="flex flex-row items-center justify-between gap-2 px-4"><CardTitle className="text-sm">{title}</CardTitle>{actions}</CardHeader>
      <CardContent className="px-2">{empty ? <p className="px-2 py-8 text-center text-sm text-muted-foreground">No data for these filters.</p> : children}</CardContent>
    </Card>
  )
}

export function Refreshed({ at, onRefresh, busy }: { at: string | null | undefined; onRefresh?: () => void; busy?: boolean }) {
  return (
    <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
      Last refreshed {at ? formatDateTime(at) : '—'}
      {onRefresh ? <Button size="icon" variant="ghost" className="size-6" onClick={onRefresh} aria-label="Refresh" disabled={busy}><RefreshCw className={cn('size-3.5', busy && 'animate-spin')} /></Button> : null}
    </span>
  )
}

/** Shared filter bar. `show` limits which controls appear. */
export function InsightFilterBar({ f, set, show = ['warehouse', 'product', 'grade', 'batchStatus', 'date'] }: { f: InsightFilters; set: (p: Partial<InsightFilters>) => void; show?: string[] }) {
  const products = useOptions<Product>('/products')
  const grades = useOptions<Grade>('/product-grades')
  const err = dateRangeError(f)
  return (
    <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
      {show.includes('warehouse') ? <WarehouseFilter value={f.warehouse} onChange={(v) => set({ warehouse: v === '__all__' ? ANY : v })} /> : null}
      {show.includes('product') ? (
        <Select value={f.product} onValueChange={(v) => set({ product: v })}>
          <SelectTrigger className="w-full sm:w-44" aria-label="Product"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value={ANY}>All products</SelectItem>{(products.data ?? []).map((p) => <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>)}</SelectContent>
        </Select>
      ) : null}
      {show.includes('grade') ? (
        <Select value={f.grade} onValueChange={(v) => set({ grade: v })}>
          <SelectTrigger className="w-full sm:w-36" aria-label="Grade"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value={ANY}>All grades</SelectItem>{(grades.data ?? []).map((g) => <SelectItem key={g.id} value={g.id}>{g.name}</SelectItem>)}</SelectContent>
        </Select>
      ) : null}
      {show.includes('batchStatus') ? (
        <Select value={f.batchStatus} onValueChange={(v) => set({ batchStatus: v })}>
          <SelectTrigger className="w-full sm:w-44" aria-label="Batch status"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ANY}>All batch statuses</SelectItem>
            <SelectItem value="PENDING_PUTAWAY">Awaiting putaway</SelectItem>
            <SelectItem value="PARTIALLY_PUT_AWAY">Partially put away</SelectItem>
            <SelectItem value="PUT_AWAY">Put away</SelectItem>
          </SelectContent>
        </Select>
      ) : null}
      {show.includes('date') ? (
        <div className="flex items-center gap-1.5">
          <Input type="date" aria-label="From" value={f.from} onChange={(e) => set({ from: e.target.value })} className="w-36" />
          <span className="text-xs text-muted-foreground">to</span>
          <Input type="date" aria-label="To" value={f.to} onChange={(e) => set({ to: e.target.value })} className="w-36" aria-invalid={!!err} />
        </div>
      ) : null}
      {err ? <span className="text-xs text-destructive">{err}</span> : null}
    </div>
  )
}
