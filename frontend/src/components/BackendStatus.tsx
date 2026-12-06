import { Server, ServerOff, WifiOff } from 'lucide-react'

import { type BackendState, useBackendState } from '@/lib/api/status'
import { cn } from '@/lib/utils'

const STYLES: Record<BackendState, { label: string; className: string; Icon: typeof Server }> = {
  checking: {
    label: 'Connecting…',
    className: 'border-border bg-muted text-muted-foreground',
    Icon: Server,
  },
  connected: {
    label: 'Connected',
    className: 'border-success/30 bg-success/10 text-success',
    Icon: Server,
  },
  unreachable: {
    label: 'Server unreachable',
    className: 'border-destructive/30 bg-destructive/10 text-destructive',
    Icon: ServerOff,
  },
  offline: {
    label: 'Offline',
    className: 'border-warning/40 bg-warning/15 text-warning-foreground dark:text-warning',
    Icon: WifiOff,
  },
}

/** Compact pill for the top bar. Combines browser connectivity with the API health probe. */
export function BackendStatusPill() {
  const state = useBackendState()
  const { label, className, Icon } = STYLES[state]
  return (
    <span
      role="status"
      aria-live="polite"
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium',
        className,
      )}
    >
      <Icon className="size-3.5" />
      <span className="hidden sm:inline">{label}</span>
    </span>
  )
}
