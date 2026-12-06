/**
 * Read cache: replaces the local snapshot with `/sync/pull` results.
 *
 * The cache is display data only. Stock figures are the server's balances at `server_time`
 * and are shown as "as of …, may be outdated"; they are never sent back to the server.
 */

import type { PullOut } from '@/lib/api/types'

import { guarded, type UserDb } from './db'

export const LAST_PULL = 'lastPull'
export const LAST_SYNC = 'lastSync'
/** Cached stock older than this is flagged as stale in the UI. */
export const STALE_AFTER_MS = 15 * 60_000

export interface PullMeta {
  serverTime: string
  localTime: string
  truncated: string[]
  warehouseId: string | null
  counts: Record<string, number>
}

export async function applyPull(db: UserDb, data: PullOut): Promise<PullMeta> {
  const meta: PullMeta = {
    serverTime: data.server_time,
    localTime: new Date().toISOString(),
    truncated: data.truncated,
    warehouseId: data.warehouse_id,
    counts: {
      products: data.products.length,
      grades: data.grades.length,
      warehouses: data.warehouses.length,
      locations: data.locations.length,
      batches: data.batches.length,
      balances: data.balances.length,
      purchase_orders: data.purchase_orders.length,
      inspection_lines: data.inspection_lines.length,
      picking_tasks: data.picking_tasks.length,
      dispatchable: data.dispatchable.length,
    },
  }
  await guarded(() => db.transaction('rw', [...db.cacheTables(), db.meta], async () => {
    for (const t of db.cacheTables()) await t.clear()
    await db.products.bulkPut(data.products)
    await db.grades.bulkPut(data.grades)
    await db.warehouses.bulkPut(data.warehouses)
    await db.locations.bulkPut(data.locations)
    await db.batches.bulkPut(data.batches)
    await db.balances.bulkPut(data.balances)
    await db.purchaseOrders.bulkPut(data.purchase_orders)
    await db.inspectionLines.bulkPut(data.inspection_lines)
    await db.pickingTasks.bulkPut(data.picking_tasks)
    await db.dispatchable.bulkPut(data.dispatchable)
    await db.meta.put({ key: LAST_PULL, value: meta })
  }))
  return meta
}

export async function pullMeta(db: UserDb): Promise<PullMeta | null> {
  return ((await db.meta.get(LAST_PULL))?.value as PullMeta | undefined) ?? null
}

export function isStale(meta: PullMeta | null, now = Date.now()): boolean {
  return !meta || now - Date.parse(meta.localTime) > STALE_AFTER_MS
}

/** Remove the read cache (sign-out). The outbox is not touched. */
export async function clearCache(db: UserDb): Promise<void> {
  await guarded(() => db.transaction('rw', [...db.cacheTables(), db.meta], async () => {
    for (const t of db.cacheTables()) await t.clear()
    await db.meta.delete(LAST_PULL)
  }))
}
