/** Stock-control constants and hooks shared by the Phase 4 pages. */
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'

import { ConfirmDialog, type ConfirmRequest } from '@/components/ConfirmDialog'
import { ReasonDialog, type ReasonRequest } from '@/components/procurement/ReasonDialog'
import { api } from '@/lib/api/client'
import { useWrite } from '@/lib/api/hooks'
import type { BalanceRow, MovementType, Page } from '@/lib/api/types'
import { toastError } from '@/lib/forms'

export const ALL = '__all__'
export const opt = (v: string) => (v === ALL ? undefined : v)

export const MOVEMENT_LABEL: Record<MovementType, string> = {
  PUTAWAY: 'Putaway',
  QUARANTINE_PLACEMENT: 'Quarantine placement',
  TRANSFER_OUT: 'Transfer out',
  TRANSFER_IN: 'Transfer in',
  ADJUSTMENT_INCREASE: 'Adjustment +',
  ADJUSTMENT_DECREASE: 'Adjustment −',
  RECONCILIATION_INCREASE: 'Count variance +',
  RECONCILIATION_DECREASE: 'Count variance −',
  WASTAGE: 'Wastage',
  DISPATCH: 'Dispatch',
}

/** Where a ledger row's document lives in the UI. */
export function referencePath(type: string, id: string): string | null {
  return { transfer: `/transfers/${id}`, stock_adjustment: `/adjustments/${id}`, wastage: `/wastage/${id}`, dispatch: `/dispatches/${id}` }[type] ?? null
}

export const WASTAGE_REASONS: Record<string, string> = {
  SPOILAGE: 'Spoilage',
  PHYSICAL_DAMAGE: 'Physical damage',
  HANDLING_LOSS: 'Handling loss',
  QUALITY_DETERIORATION: 'Quality deterioration',
  OTHER: 'Other',
}

export const ADJUSTMENT_TYPES: Record<string, string> = {
  QUANTITY_CORRECTION: 'Quantity correction',
  PHYSICAL_COUNT: 'Physical count',
  DATA_ENTRY: 'Data-entry error',
  OTHER: 'Other',
}

/** Load a specific balance (for ?batch_id=&location_id= prefill links). */
export function usePrefillBalance(batchId: string | null, locationId: string | null) {
  return useQuery({
    queryKey: ['/inventory/balances', 'prefill', batchId, locationId],
    queryFn: ({ signal }) => api.get<Page<BalanceRow>>('/inventory/balances', { batch_id: batchId!, location_id: locationId!, page_size: 1 }, signal),
    enabled: !!batchId && !!locationId,
    select: (p) => p.items[0] ?? null,
  })
}

/**
 * Workflow actions for one document: plain confirmations and reason-required actions,
 * each with its own idempotency key that is reused on retry.
 */
export function useDocActions<T>(base: string, invalidate: string[]) {
  const [confirm, setConfirm] = useState<ConfirmRequest | null>(null)
  const [reason, setReason] = useState<ReasonRequest | null>(null)
  const action = useWrite<{ path: string; body?: unknown }, T>(({ path, body }, key) => api.post(`${base}/${path}`, body ?? {}, key), invalidate)
  const ask = (path: string, title: string, description: string, confirmLabel: string, success: string, opts: { destructive?: boolean; body?: unknown } = {}) =>
    setConfirm({
      title, description, confirmLabel, destructive: opts.destructive,
      onConfirm: async () => {
        try {
          await action.mutateAsync({ path, body: opts.body })
          toast.success(success)
        } catch (err) {
          toastError(err, 'Action failed')
          throw err
        }
      },
    })
  const askReason = (path: string, title: string, description: string, confirmLabel: string, success: string, opts: { destructive?: boolean; placeholder?: string } = {}) =>
    setReason({
      title, description, confirmLabel, destructive: opts.destructive, placeholder: opts.placeholder,
      onConfirm: async (r) => {
        await action.mutateAsync({ path, body: { reason: r } })
        toast.success(success)
      },
    })
  const dialogs = (
    <>
      <ConfirmDialog request={confirm} onClose={() => setConfirm(null)} />
      <ReasonDialog request={reason} onClose={() => setReason(null)} />
    </>
  )
  return { ask, askReason, dialogs, busy: action.isPending }
}
