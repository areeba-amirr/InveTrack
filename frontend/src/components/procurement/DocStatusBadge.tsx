import type { GRNStatus, POStatus } from '@/lib/api/types'
import { cn } from '@/lib/utils'

type Tone = 'neutral' | 'info' | 'warning' | 'success' | 'danger' | 'progress'

const TONES: Record<Tone, string> = {
  neutral: 'border-border bg-muted text-muted-foreground',
  info: 'border-chart-2/30 bg-chart-2/10 text-chart-2',
  warning: 'border-warning/40 bg-warning/15 text-warning-foreground dark:text-warning',
  progress: 'border-primary/30 bg-primary/10 text-primary',
  success: 'border-success/30 bg-success/10 text-success',
  danger: 'border-destructive/30 bg-destructive/10 text-destructive',
}

const PO: Record<POStatus, [string, Tone]> = {
  DRAFT: ['Draft', 'neutral'],
  PENDING_APPROVAL: ['Pending approval', 'warning'],
  APPROVED: ['Approved', 'info'],
  PARTIALLY_RECEIVED: ['Partially received', 'progress'],
  FULLY_RECEIVED: ['Fully received', 'success'],
  CANCELLED: ['Cancelled', 'danger'],
}

const GRN: Record<GRNStatus, [string, Tone]> = {
  DRAFT: ['Draft', 'neutral'],
  SUBMITTED: ['Awaiting verification', 'warning'],
  VERIFIED: ['Verified', 'success'],
  CANCELLED: ['Cancelled', 'danger'],
}

function Pill({ label, tone, className }: { label: string; tone: Tone; className?: string }) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap', TONES[tone], className)}>
      <span className="size-1.5 rounded-full bg-current" aria-hidden />
      {label}
    </span>
  )
}

export function POStatusBadge({ status, className }: { status: POStatus; className?: string }) {
  const [label, tone] = PO[status]
  return <Pill label={label} tone={tone} className={className} />
}

export function GRNStatusBadge({ status, reversed, className }: { status: GRNStatus; reversed?: boolean; className?: string }) {
  if (status === 'CANCELLED' && reversed) return <Pill label="Reversed" tone="danger" className={className} />
  const [label, tone] = GRN[status]
  return <Pill label={label} tone={tone} className={className} />
}
