/** Labels, filter state and helpers for dashboard / analytics / alerts / reports (Phase 6). */
import { useEffect, useRef, useState } from 'react'

import { api } from '@/lib/api/client'

import type { AlertType, ExpiryClass, MovementSeries, Qty6, Severity } from '@/lib/api/types'

export const ANY = '__any__'

export interface InsightFilters {
  warehouse: string
  product: string
  grade: string
  batchStatus: string
  from: string
  to: string
}

export function useInsightFilters(initial: Partial<InsightFilters> = {}) {
  const [f, setF] = useState<InsightFilters>({ warehouse: ANY, product: ANY, grade: ANY, batchStatus: ANY, from: '', to: '', ...initial })
  const set = (patch: Partial<InsightFilters>) => setF((x) => ({ ...x, ...patch }))
  return { f, set }
}

const v = (x: string) => (x === ANY || x === '' ? undefined : x)

/** Query parameters understood by every /dashboard, /analytics and /reports endpoint. */
export function toQuery(f: InsightFilters) {
  return { warehouse_id: v(f.warehouse), product_id: v(f.product), grade_id: v(f.grade), batch_status: v(f.batchStatus), date_from: v(f.from), date_to: v(f.to) }
}

export function dateRangeError(f: InsightFilters): string | null {
  return f.from && f.to && f.from > f.to ? '“From” must be on or before “to”.' : null
}

export type Unit = 'kg' | 'crates'

/** Chart values only (display): tables always show the exact decimal strings. */
export function unitValue(q: Qty6, unit: Unit): number {
  return unit === 'kg' ? Number(q.kg) : q.crates
}

export const ALERT_TYPE_LABEL: Record<AlertType, string> = {
  EXPIRING: 'Expiring stock',
  EXPIRED: 'Expired stock',
  LOW_STOCK: 'Low stock',
  OVERSTOCK: 'Overstock',
  HIGH_WASTAGE: 'High wastage',
  PENDING_QC: 'Pending quality inspection',
  PENDING_PUTAWAY: 'Pending putaway',
  DELAYED_PO: 'Delayed purchase order',
  PENDING_GRN_VERIFICATION: 'GRN awaiting verification',
  SO_DELAYED: 'Sales order delayed',
  PICKING_EXCEPTION: 'Picking exception',
  PENDING_DISPATCH: 'Pending dispatch',
}

export const SEVERITIES: Severity[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']

export const EXPIRY_LABEL: Record<ExpiryClass, string> = {
  EXPIRED: 'Expired (best-before passed)',
  ESTIMATE_PASSED: 'Estimate passed (no supplier date)',
  WITHIN_1: 'Within 1 day',
  WITHIN_3: 'Within 3 days',
  WITHIN_7: 'Within 7 days',
  WITHIN_15: 'Within 15 days',
  SAFE: 'Safe (beyond 15 days)',
  NO_DATE: 'No expiry information',
}

export const MOVEMENT_SERIES: { key: MovementSeries; label: string; color: string }[] = [
  { key: 'received', label: 'Received (GRN)', color: 'var(--chart-2)' },
  { key: 'put_away', label: 'Put away', color: 'var(--chart-1)' },
  { key: 'transferred', label: 'Internal transfers', color: 'var(--chart-3)' },
  { key: 'adjusted_in', label: 'Adjustments +', color: 'var(--chart-4)' },
  { key: 'adjusted_out', label: 'Adjustments −', color: 'var(--chart-5)' },
  { key: 'wastage', label: 'Wastage', color: 'var(--destructive)' },
  { key: 'dispatched', label: 'Dispatched', color: 'var(--primary)' },
]

export const RULE_FIELD_LABEL: Record<string, string> = {
  threshold_kg: 'Kg',
  threshold_crates: 'Crates',
  threshold_pct: '%',
  threshold_days: 'Days',
  threshold_hours: 'Hours',
}

/** Re-evaluate alert rules on open when the last run is stale (server decides; idempotent). */
export function useStaleAlertEvaluation(enabled: boolean) {
  const done = useRef(false)
  useEffect(() => {
    if (!enabled || done.current) return
    done.current = true
    void api.post('/alerts/evaluate', { only_if_stale: true }, crypto.randomUUID()).catch(() => undefined)
  }, [enabled])
}
