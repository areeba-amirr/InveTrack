/** Labels for offline transactions, statuses and conflict types (Phase 7). */

import type { Tone } from '@/components/inventory/common'
import type { OpType } from '@/lib/api/types'

import type { LocalStatus } from './db'

export const LOCAL_STATUS: Record<LocalStatus, [string, Tone, string]> = {
  PENDING: ['Saved on device · waiting', 'warning', 'Saved on this device only. Not yet sent to the server.'],
  SYNCING: ['Synchronizing…', 'progress', 'Being sent to the server now.'],
  SYNCED: ['Synchronized', 'success', 'Accepted and recorded by the server.'],
  REJECTED: ['Rejected by server', 'danger', 'The server refused this transaction. Nothing was changed.'],
  CONFLICT: ['Needs supervisor review', 'danger', 'Server data changed while you were offline. Nothing was changed; a supervisor reviews it.'],
  BLOCKED: ['Blocked', 'neutral', 'Waits for, or was stopped by, a transaction it depends on.'],
  FAILED: ['Delivery failed · retry', 'danger', 'Could not reach the server after several attempts. Use Retry.'],
}

export const OP_LABEL: Record<OpType, string> = {
  'grn.record': 'Receiving',
  'inspection.record': 'Quality inspection',
  'putaway.record': 'Putaway',
  'picking.scan': 'Picking scan',
  'picking.pick': 'Picked quantity',
  'picking.exception': 'Picking exception',
  'dispatch.record': 'Dispatch request',
}

export const CONFLICT_LABEL: Record<string, string> = {
  INSUFFICIENT_STOCK: 'Stock no longer available',
  RESERVATION_CHANGED: 'Reservation changed',
  BATCH_UNAVAILABLE: 'Batch unavailable (expired / quarantine / inactive)',
  BATCH_CODE_COLLISION: 'Duplicate batch code',
  LOCATION_INVALID: 'Location no longer valid',
  STALE_REFERENCE: 'Record no longer exists',
  INVALID_STATE: 'Record changed state',
  DISPATCH_REJECTED: 'Dispatch rejected',
}

/** Same normalization as the server's scanner input: printable characters, trimmed, upper-case. */
export const normalizeCode = (raw: string) => [...raw].filter((ch) => ch >= ' ' && ch !== '\u007f').join('').trim().toUpperCase()
