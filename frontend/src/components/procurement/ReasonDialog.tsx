import { Loader2 } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { errorMessage } from '@/lib/forms'

export interface ReasonRequest {
  title: string
  description: string
  label?: string
  placeholder?: string
  confirmLabel: string
  destructive?: boolean
  onConfirm: (reason: string) => Promise<unknown>
}

/** Confirmation that requires a written reason (reject, cancel, return, reverse, over-receipt). */
export function ReasonDialog({ request, onClose }: { request: ReasonRequest | null; onClose: () => void }) {
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const close = () => {
    if (busy) return
    setReason('')
    setError(null)
    onClose()
  }
  const submit = async () => {
    if (!request) return
    if (reason.trim().length < 3) {
      setError('Please give a reason (at least 3 characters).')
      return
    }
    setBusy(true)
    setError(null)
    try {
      await request.onConfirm(reason.trim())
      setReason('')
      onClose()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog open={request !== null} onOpenChange={(o) => !o && close()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{request?.title}</DialogTitle>
          <DialogDescription>{request?.description}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="reason">
            {request?.label ?? 'Reason'} <span className="text-destructive">*</span>
          </Label>
          <Textarea id="reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder={request?.placeholder} maxLength={1000} disabled={busy} autoFocus />
          <p className="text-xs text-muted-foreground">Recorded in the audit log with your name and the time.</p>
        </div>
        {error ? (
          <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive" role="alert">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button variant={request?.destructive ? 'destructive' : 'default'} onClick={() => void submit()} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : null}
            {request?.confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
