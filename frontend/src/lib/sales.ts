/** Labels and helpers for the sales / outbound pages (Phase 5). */
import type { AllocationBasis, ExceptionType, Resolution, UnitQty } from '@/lib/api/types'
import { toGrams } from '@/lib/qty'

export const BASIS_LABEL: Record<AllocationBasis, string> = {
  BEST_BEFORE: 'Best-before (supplier)',
  ESTIMATED_EXPIRY: 'Estimated expiry',
  RECEIVED_DATE: 'Received date (FIFO)',
}

export const BASIS_HELP: Record<AllocationBasis, string> = {
  BEST_BEFORE: 'Ranked by the actual best-before date supplied with the goods (FEFO).',
  ESTIMATED_EXPIRY: 'No supplier best-before: ranked by the shelf-life estimate (FEFO, estimated).',
  RECEIVED_DATE: 'No expiry information: ranked by received date (FIFO fallback), after dated stock.',
}

export const EXCEPTION_LABEL: Record<ExceptionType, string> = {
  SHORTAGE: 'Shortage',
  DAMAGED: 'Damaged goods',
  LOCATION_DISCREPANCY: 'Location discrepancy',
  WRONG_BATCH: 'Wrong batch in location',
}

export const RESOLUTION_LABEL: Record<Resolution, string> = {
  RELEASE_SHORTFALL: 'Release the shortfall',
  REPICK: 'Re-pick (scan again)',
  ACCEPT_AS_IS: 'Accept as picked',
}

export const RESOLUTION_HELP: Record<Resolution, string> = {
  RELEASE_SHORTFALL: 'The unpicked part of the reservation is given back to available stock; the order line shows a shortage that can be re-allocated.',
  REPICK: 'The scan is cleared so the picker can pick again. Nothing else changes.',
  ACCEPT_AS_IS: 'The line is closed as picked. Any unpicked reservation stays until the order is dispatched or short-closed.',
}

export function hasShortage(q: UnitQty): boolean {
  return (q.crates ?? 0) > 0 || toGrams(q.kg ?? '0') > 0n
}

/** Query roots refreshed after any order / allocation / picking / dispatch action. */
export const ORDER_INVALIDATE = ['/sales-orders', '/reservations', '/picking-tasks', '/picking-exceptions', '/dispatches', '/stock/availability', '/traceability', '/inventory/balances', '/inventory/dashboard', '/inventory/summary', '/inventory/movements']
