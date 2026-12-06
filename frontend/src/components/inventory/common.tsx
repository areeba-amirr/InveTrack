import { ShieldAlert } from 'lucide-react'

import { Skeleton } from '@/components/ui/skeleton'
import { useBlobUrl } from '@/lib/blob'
import type { BatchStatus, InspectionStatus } from '@/lib/api/types'
import { formatCrates, formatKg } from '@/lib/qty'
import { cn } from '@/lib/utils'

const TONE = {
  neutral: 'border-border bg-muted text-muted-foreground',
  warning: 'border-warning/40 bg-warning/15 text-warning-foreground dark:text-warning',
  progress: 'border-primary/30 bg-primary/10 text-primary',
  success: 'border-success/30 bg-success/10 text-success',
  danger: 'border-destructive/30 bg-destructive/10 text-destructive',
}

export type Tone = keyof typeof TONE

export function Pill({ label, tone, className }: { label: string; tone: keyof typeof TONE; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap', TONE[tone], className)}>
      <span className="size-1.5 rounded-full bg-current" aria-hidden />
      {label}
    </span>
  )
}

const BATCH: Record<BatchStatus, [string, keyof typeof TONE]> = {
  PENDING_PUTAWAY: ['Awaiting putaway', 'warning'],
  PARTIALLY_PUT_AWAY: ['Partially put away', 'progress'],
  PUT_AWAY: ['Put away', 'success'],
}

export function BatchStatusBadge({ status, quarantine }: { status: BatchStatus; quarantine: boolean }) {
  const [label, tone] = BATCH[status]
  return <Pill label={quarantine && status === 'PUT_AWAY' ? 'In quarantine' : quarantine && status === 'PENDING_PUTAWAY' ? 'Awaiting quarantine' : label} tone={quarantine && status === 'PUT_AWAY' ? 'danger' : tone} />
}

export function InspectionStatusBadge({ status }: { status: InspectionStatus }) {
  const map: Record<InspectionStatus, [string, keyof typeof TONE]> = { DRAFT: ['Draft', 'neutral'], COMPLETED: ['Completed', 'success'], CANCELLED: ['Cancelled', 'danger'] }
  const [label, tone] = map[status]
  return <Pill label={label} tone={tone} />
}

export function QuarantineBadge() {
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-destructive/30 bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive">
      <ShieldAlert className="size-3" /> Quarantine · not saleable
    </span>
  )
}

/** Crates and kg side by side (independent measurements). `null` = unit not tracked. */
export function Qty({ crates, kg, className }: { crates: number | null | undefined; kg: string | null | undefined; className?: string }) {
  return (
    <div className={cn('tabular flex flex-col text-xs leading-tight', className)}>
      {crates !== null && crates !== undefined ? <span className="font-medium">{formatCrates(crates)}</span> : null}
      {kg !== null && kg !== undefined ? <span className="text-muted-foreground">{formatKg(kg)}</span> : null}
      {(crates === null || crates === undefined) && (kg === null || kg === undefined) ? <span className="text-muted-foreground">—</span> : null}
    </div>
  )
}

export function BarcodeImage({ batchId, symbology, className, alt }: { batchId: string; symbology: 'qr' | 'code128'; className?: string; alt: string }) {
  const { url, error } = useBlobUrl(`/batches/${batchId}/barcode.svg`, { symbology })
  if (error) return <p className="text-xs text-destructive">Barcode unavailable</p>
  if (!url) return <Skeleton className={cn('bg-muted', className)} />
  return <img src={url} alt={alt} className={cn('bg-white p-1', className)} />
}
