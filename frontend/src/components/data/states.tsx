import { CircleAlert, Inbox, Lock, RefreshCw } from 'lucide-react'
import type { ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { ApiError } from '@/lib/api/client'
import { describeApiError } from '@/lib/api/status'

export function EmptyState({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-14 text-center">
      <div className="grid size-10 place-items-center rounded-full bg-muted text-muted-foreground">
        <Inbox className="size-5" />
      </div>
      <p className="text-sm font-medium">{title}</p>
      {description ? <p className="max-w-sm text-sm text-muted-foreground">{description}</p> : null}
      {action}
    </div>
  )
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message =
    error instanceof ApiError && !error.isUnreachable && error.kind === 'http' ? error.message : describeApiError(error)
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-14 text-center" role="alert">
      <div className="grid size-10 place-items-center rounded-full bg-destructive/10 text-destructive">
        <CircleAlert className="size-5" />
      </div>
      <p className="text-sm font-medium">Could not load data</p>
      <p className="max-w-sm text-sm text-muted-foreground">{message}</p>
      {onRetry ? (
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RefreshCw /> Retry
        </Button>
      ) : null}
    </div>
  )
}

export function AccessDenied() {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-20 text-center">
      <div className="grid size-12 place-items-center rounded-full bg-muted text-muted-foreground">
        <Lock className="size-6" />
      </div>
      <p className="font-medium">You do not have access to this page</p>
      <p className="max-w-sm text-sm text-muted-foreground">
        Your role does not include permission to view this information. Contact an administrator if you need access.
      </p>
    </div>
  )
}
