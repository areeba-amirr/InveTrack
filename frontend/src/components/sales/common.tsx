/** Shared building blocks for the sales / outbound pages (Phase 5). */
import { AlertTriangle } from 'lucide-react'

import { Pill, type Tone } from '@/components/inventory/common'
import type { AllocationBasis, DispatchStatus, OrderStatus, PickLineStatus, ReservationStatus, TaskStatus, UnitQty } from '@/lib/api/types'
import { formatBusinessDate } from '@/lib/format'
import { formatCrates, formatKg, toGrams } from '@/lib/qty'
import { BASIS_HELP, BASIS_LABEL, hasShortage } from '@/lib/sales'
import { cn } from '@/lib/utils'

type AnyStatus = OrderStatus | ReservationStatus | TaskStatus | PickLineStatus | DispatchStatus | 'OPEN' | 'RESOLVED'

const STATUS: Record<AnyStatus, [string, Tone]> = {
  DRAFT: ['Draft', 'neutral'],
  SUBMITTED: ['Awaiting confirmation', 'warning'],
  CONFIRMED: ['Confirmed', 'progress'],
  PARTIALLY_RESERVED: ['Partially reserved', 'warning'],
  RESERVED: ['Reserved', 'progress'],
  PICKING: ['Picking', 'progress'],
  PARTIALLY_DISPATCHED: ['Partially dispatched', 'warning'],
  DISPATCHED: ['Dispatched', 'success'],
  CANCELLED: ['Cancelled', 'neutral'],
  ACTIVE: ['Active', 'progress'],
  PARTIALLY_CONSUMED: ['Partially consumed', 'progress'],
  CONSUMED: ['Consumed', 'success'],
  RELEASED: ['Released', 'neutral'],
  PENDING: ['Pending', 'neutral'],
  ASSIGNED: ['Assigned', 'progress'],
  IN_PROGRESS: ['In progress', 'progress'],
  PARTIALLY_PICKED: ['Partially picked', 'warning'],
  PICKED: ['Picked', 'success'],
  EXCEPTION: ['Exception', 'danger'],
  SHORT: ['Short (released)', 'warning'],
  READY: ['Ready', 'progress'],
  OPEN: ['Open', 'danger'],
  RESOLVED: ['Resolved', 'success'],
}

export function SalesStatusBadge({ status }: { status: AnyStatus }) {
  const [label, tone] = STATUS[status] ?? [status, 'neutral']
  return <Pill label={label} tone={tone} />
}

/** One quantity bucket: crates and kg, only for units that apply (null = not ordered). */
export function UnitCell({ q, tone, emptyAsDash = true }: { q: UnitQty; tone?: string; emptyAsDash?: boolean }) {
  if (q.crates === null && q.kg === null) return <span className="text-xs text-muted-foreground">{emptyAsDash ? '—' : ''}</span>
  return (
    <div className={cn('tabular flex flex-col text-xs leading-tight', tone)}>
      {q.crates !== null ? <span className="font-medium">{formatCrates(q.crates)}</span> : null}
      {q.kg !== null ? <span className="text-muted-foreground">{formatKg(q.kg)}</span> : null}
    </div>
  )
}

export function ShortageCell({ q }: { q: UnitQty }) {
  if (!hasShortage(q)) return <span className="text-xs text-success">None</span>
  return (
    <div className="flex items-start gap-1 text-destructive">
      <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
      <UnitCell q={{ crates: q.crates || null, kg: q.kg && toGrams(q.kg) > 0n ? q.kg : null }} />
    </div>
  )
}

/** Which date ranked a batch, shown honestly (actual vs estimate vs FIFO). */
export function BasisCell({ basis, date, estimatePassed, rank }: { basis: AllocationBasis; date: string; estimatePassed?: boolean; rank?: number | null }) {
  return (
    <div className="text-xs leading-tight" title={BASIS_HELP[basis]}>
      <div className="font-medium">{rank ? <span className="mr-1 text-muted-foreground">#{rank}</span> : null}{BASIS_LABEL[basis]}</div>
      <div className={cn('tabular', basis === 'BEST_BEFORE' ? '' : 'text-muted-foreground')}>
        {formatBusinessDate(date)}{basis === 'ESTIMATED_EXPIRY' ? ' (est.)' : ''}
      </div>
      {estimatePassed ? <div className="text-warning-foreground dark:text-warning">Estimate passed</div> : null}
    </div>
  )
}
