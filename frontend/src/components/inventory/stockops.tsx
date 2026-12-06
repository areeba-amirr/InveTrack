/** Shared building blocks for stock-control pages (Phase 4). */
import { useQuery } from '@tanstack/react-query'
import { CircleAlert, Info, Loader2 } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'

import { SearchInput } from '@/components/data/ListToolbar'
import { Pill, Qty, QuarantineBadge, type Tone } from '@/components/inventory/common'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api/client'
import { useOptions } from '@/lib/api/hooks'
import type { BalanceRow, BalanceSnapshot, BatchBrief, CountStatus, DocStatus, MovementType, Page, TransferStatus, Warehouse } from '@/lib/api/types'
import { formatDateTime } from '@/lib/format'
import { formatCrates, formatKg, formatSigned } from '@/lib/qty'
import { ALL, MOVEMENT_LABEL } from '@/lib/stockops'
import { cn } from '@/lib/utils'

const STATUS: Record<TransferStatus | DocStatus | CountStatus, [string, Tone]> = {
  DRAFT: ['Draft', 'neutral'],
  PENDING_APPROVAL: ['Awaiting approval', 'warning'],
  APPROVED: ['Approved', 'progress'],
  IN_TRANSIT: ['In transit', 'warning'],
  COMPLETED: ['Completed', 'success'],
  APPLIED: ['Applied', 'success'],
  REJECTED: ['Rejected', 'danger'],
  CANCELLED: ['Cancelled', 'neutral'],
  OPEN: ['Counting', 'progress'],
  SUBMITTED: ['Awaiting review', 'warning'],
}

export function DocStatusBadge({ status }: { status: TransferStatus | DocStatus | CountStatus }) {
  const [label, tone] = STATUS[status]
  return <Pill label={label} tone={tone} />
}

export function MovementTypeBadge({ type }: { type: MovementType }) {
  const tone: Tone = type === 'DISPATCH' ? 'progress' : type === 'WASTAGE' ? 'danger' : type.endsWith('DECREASE') || type === 'TRANSFER_OUT' ? 'warning' : type === 'QUARANTINE_PLACEMENT' ? 'danger' : 'success'
  return <Pill label={MOVEMENT_LABEL[type]} tone={tone} />
}

export function WarehouseFilter({ value, onChange, allLabel = 'All warehouses' }: { value: string; onChange: (v: string) => void; allLabel?: string | null }) {
  const warehouses = useOptions<Warehouse>('/warehouses')
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-full sm:w-52" aria-label="Warehouse"><SelectValue placeholder="Select warehouse" /></SelectTrigger>
      <SelectContent>
        {allLabel ? <SelectItem value={ALL}>{allLabel}</SelectItem> : null}
        {(warehouses.data ?? []).map((w) => <SelectItem key={w.id} value={w.id}>{w.code} · {w.name}</SelectItem>)}
      </SelectContent>
    </Select>
  )
}

export function StatusFilter<S extends string>({ value, onChange, options }: { value: string; onChange: (v: string) => void; options: S[] }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-full sm:w-48" aria-label="Status"><SelectValue /></SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>All statuses</SelectItem>
        {options.map((s) => <SelectItem key={s} value={s}>{STATUS[s as keyof typeof STATUS]?.[0] ?? s}</SelectItem>)}
      </SelectContent>
    </Select>
  )
}

export function Meta({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn('flex flex-col gap-0.5', className)}>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium">{children}</dd>
    </div>
  )
}

export function Banner({ tone, children }: { tone: 'warning' | 'danger' | 'info'; children: ReactNode }) {
  const Icon = tone === 'info' ? Info : CircleAlert
  return (
    <div className={cn('mb-4 flex gap-2.5 rounded-md border px-3 py-2.5 text-sm',
      tone === 'warning' && 'border-warning/40 bg-warning/10', tone === 'danger' && 'border-destructive/30 bg-destructive/5 text-destructive', tone === 'info' && 'border-chart-2/30 bg-chart-2/5')}>
      <Icon className="mt-0.5 size-4 shrink-0" />
      <div>{children}</div>
    </div>
  )
}

export function BatchCell({ batch }: { batch: BatchBrief }) {
  return (
    <div>
      <Link className="font-mono text-[13px] text-primary hover:underline" to={`/inventory/batches/${batch.id}`} onClick={(e) => e.stopPropagation()}>{batch.batch_code}</Link>
      <div className="text-xs text-muted-foreground">{batch.product.name} · {batch.grade.name}</div>
      {batch.is_quarantine ? <div className="mt-0.5"><QuarantineBadge /></div> : null}
    </div>
  )
}

export function BatchQty({ batch, crates, kg, className }: { batch: BatchBrief; crates: number; kg: string; className?: string }) {
  return <Qty crates={batch.tracks_crates ? crates : null} kg={batch.tracks_kg ? kg : null} className={className} />
}

export function SignedQty({ batch, crates, kg }: { batch: BatchBrief; crates: number | null; kg: string | null }) {
  const tone = (v: number | string | null) => (v === null ? '' : String(v).startsWith('-') ? 'text-destructive' : Number(v) > 0 ? 'text-success' : 'text-muted-foreground')
  return (
    <div className="tabular flex flex-col text-xs leading-tight">
      {batch.tracks_crates ? <span className={cn('font-medium', tone(crates))}>{formatSigned(crates, 'crates')} crates</span> : null}
      {batch.tracks_kg ? <span className={tone(kg)}>{formatSigned(kg, 'kg')} kg</span> : null}
    </div>
  )
}

export function Snapshot({ batch, value }: { batch: BatchBrief; value: BalanceSnapshot | null }) {
  if (!value) return <span className="text-muted-foreground">—</span>
  return <span className="tabular">{[batch.tracks_crates ? formatCrates(value.crates) : null, batch.tracks_kg ? formatKg(value.kg) : null].filter(Boolean).join(' · ')}</span>
}

/** Who did what, when — the document's history. */
export function Trail({ steps }: { steps: { label: string; who: { full_name: string } | null; at: string | null; note?: string | null }[] }) {
  const done = steps.filter((s) => s.at)
  return (
    <ol className="flex flex-col gap-3">
      {done.map((s) => (
        <li key={s.label} className="flex gap-3 text-sm">
          <span className="mt-1.5 size-2 shrink-0 rounded-full bg-primary" aria-hidden />
          <div>
            <div className="font-medium">{s.label}{s.who ? <span className="font-normal text-muted-foreground"> · {s.who.full_name}</span> : null}</div>
            <div className="tabular text-xs text-muted-foreground">{formatDateTime(s.at)}</div>
            {s.note ? <div className="mt-0.5 text-xs whitespace-pre-wrap">{s.note}</div> : null}
          </div>
        </li>
      ))}
    </ol>
  )
}

/**
 * Pick a (batch, location) balance to act on. Searches non-zero balances the user can see;
 * `quarantine` limits to quarantine (true) or saleable (false) stock.
 */
export function StockPicker({ value, onChange, quarantine, warehouseId }: { value: BalanceRow | null; onChange: (b: BalanceRow | null) => void; quarantine?: boolean; warehouseId?: string }) {
  const [q, setQ] = useState('')
  const rows = useQuery({
    queryKey: ['/inventory/balances', 'picker', q, quarantine, warehouseId],
    queryFn: ({ signal }) => api.get<Page<BalanceRow>>('/inventory/balances', { q: q || undefined, quarantine, warehouse_id: warehouseId, page_size: 20 }, signal),
    enabled: !value,
  })
  if (value) {
    return (
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-md border bg-muted/30 p-3">
        <div>
          <div className="font-mono text-sm font-semibold">{value.batch_code}</div>
          <div className="text-xs text-muted-foreground">{value.product.name} · {value.grade.name} · {value.warehouse.code} / <span className="font-mono">{value.location.full_code}</span></div>
          {value.is_quarantine ? <div className="mt-1"><QuarantineBadge /></div> : null}
        </div>
        <div className="flex items-center gap-3">
          <div className="text-right text-xs text-muted-foreground">On hand<Qty crates={value.product.track_crates ? value.crates : null} kg={value.product.track_weight ? value.kg : null} className="items-end text-foreground" /></div>
          <button type="button" className="text-xs text-primary hover:underline" onClick={() => onChange(null)}>Change</button>
        </div>
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-2 rounded-md border p-2">
      <SearchInput value={q} onChange={setQ} placeholder="Search batch code or bin" />
      {rows.isPending ? <div className="flex items-center gap-2 p-3 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" /> Loading stock…</div> : null}
      {rows.data && rows.data.items.length === 0 ? <p className="p-3 text-sm text-muted-foreground">No stock found.</p> : null}
      {rows.data && rows.data.items.length > 0 ? (
        <div className="max-h-72 overflow-auto">
          <Table>
            <TableHeader><TableRow className="hover:bg-transparent"><TableHead>Batch</TableHead><TableHead>Location</TableHead><TableHead className="text-right">On hand</TableHead></TableRow></TableHeader>
            <TableBody>
              {rows.data.items.map((r) => (
                <TableRow key={r.id} className="cursor-pointer" onClick={() => onChange(r)} tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter') onChange(r) }}>
                  <TableCell><div className="font-mono text-[13px]">{r.batch_code}</div><div className="text-xs text-muted-foreground">{r.product.name} · {r.grade.name}</div></TableCell>
                  <TableCell><span className="font-mono text-[13px]">{r.location.full_code}</span><div className="text-xs text-muted-foreground">{r.warehouse.code}</div></TableCell>
                  <TableCell className="text-right"><Qty crates={r.product.track_crates ? r.crates : null} kg={r.product.track_weight ? r.kg : null} className="items-end" /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : null}
    </div>
  )
}
