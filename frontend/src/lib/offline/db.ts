/**
 * IndexedDB storage for offline work (Dexie).
 *
 * Two kinds of database:
 * - `invtrack-device`: one per browser profile. Holds the registered device (id + code), the
 *   last signed-in user's PUBLIC profile (for offline resume) and the offline batch counter.
 *   Never holds passwords, tokens or secrets.
 * - `invtrack-user-{userId}`: one per user, so users sharing a tablet never see each other's
 *   cache or queue. Holds the read cache (a stale snapshot of server data) and the outbox of
 *   transactions waiting for the server.
 *
 * The server stays authoritative: nothing here is ever sent as a "balance". Cached stock is
 * display-only and labelled with the time it was downloaded.
 */

import Dexie, { type EntityTable, type Table } from 'dexie'

import type {
  DeviceOut,
  Me,
  OffBalance,
  OffBatch,
  OffDispatchable,
  OffGrade,
  OffLocation,
  OffProduct,
  OffWarehouse,
  OperationResult,
  OpType,
  PendingLine,
  PickingTask,
  PurchaseOrder,
} from '@/lib/api/types'

/** Local life cycle of a queued transaction. */
export type LocalStatus =
  | 'PENDING' // saved on this device, waiting for synchronization
  | 'SYNCING' // being sent right now
  | 'SYNCED' // accepted by the server
  | 'REJECTED' // refused by the server (final)
  | 'CONFLICT' // refused because server state changed: needs supervisor review (final)
  | 'BLOCKED' // waits for (or was stopped by) a transaction it depends on
  | 'FAILED' // could not be delivered after repeated network failures: retry manually

export const UNSYNCED: LocalStatus[] = ['PENDING', 'SYNCING', 'BLOCKED', 'FAILED']

export interface OutboxItem {
  /** Client transaction UUID; also the Idempotency-Key the server uses. Never changes. */
  id: string
  opType: OpType
  payload: Record<string, unknown>
  dependsOn: string[]
  userId: string
  deviceId: string
  deviceCode: string
  warehouseId: string | null
  /** Human description shown in the queue ("Putaway KHI1-D003-261127-0004 → Z1-R1-B2"). */
  label: string
  /** Strictly increasing creation order on this device (timestamps can tie). */
  seq: number
  /** Batch codes this transaction issues (offline inspections). */
  issuedCodes: string[]
  createdAt: string
  updatedAt: string
  status: LocalStatus
  attempts: number
  /** Epoch ms before which an automatic retry must not happen (exponential backoff). */
  nextAttemptAt: number | null
  lastAttemptAt: string | null
  /** Delivery problem (network/server unavailable), not a server decision. */
  lastError: string | null
  /** BLOCKED because a dependency was finally refused: never sent automatically again. */
  blockedTerminal: boolean
  /** Last server answer for this transaction. */
  server: OperationResult | null
  /** This item re-enters an earlier refused transaction (new id, same data). */
  retryOf: string | null
}

export interface MetaRow {
  key: string
  value: unknown
}

export interface SyncLogRow {
  seq?: number
  at: string
  trigger: string
  outcome: string
  sent: number
  accepted: number
  rejected: number
  conflicts: number
  blocked: number
  failed: number
  message: string | null
}

export class UserDb extends Dexie {
  products!: EntityTable<OffProduct, 'id'>
  grades!: EntityTable<OffGrade, 'id'>
  warehouses!: EntityTable<OffWarehouse, 'id'>
  locations!: EntityTable<OffLocation, 'id'>
  batches!: EntityTable<OffBatch, 'id'>
  balances!: Table<OffBalance, [string, string]>
  purchaseOrders!: EntityTable<PurchaseOrder, 'id'>
  inspectionLines!: Table<PendingLine, string>
  pickingTasks!: EntityTable<PickingTask, 'id'>
  dispatchable!: EntityTable<OffDispatchable, 'order_id'>
  outbox!: EntityTable<OutboxItem, 'id'>
  meta!: EntityTable<MetaRow, 'key'>
  syncLog!: EntityTable<SyncLogRow, 'seq'>

  readonly userId: string

  constructor(userId: string) {
    super(userDbName(userId))
    this.userId = userId
    this.version(1).stores({
      products: 'id, sku, name',
      grades: 'id, code',
      warehouses: 'id, code',
      locations: 'id, warehouse_id, full_code, location_type',
      batches: 'id, &batch_code, warehouse_id, product_id, status',
      balances: '[batch_id+location_id], batch_id, location_id, warehouse_id',
      purchaseOrders: 'id, po_number, status',
      inspectionLines: 'grn.grn_item_id, grn.grn_number',
      pickingTasks: 'id, picking_number, order_id, status',
      dispatchable: 'order_id, order_number',
      outbox: 'id, &seq, status, createdAt, opType, retryOf',
      meta: 'key',
      syncLog: '++seq, at',
    })
  }

  /** Tables holding the read cache (wiped on sign-out). The outbox is never in this list. */
  cacheTables(): Table[] {
    return [this.products, this.grades, this.warehouses, this.locations, this.batches, this.balances,
      this.purchaseOrders, this.inspectionLines, this.pickingTasks, this.dispatchable]
  }
}

export interface StoredDevice extends Pick<DeviceOut, 'id' | 'code' | 'name'> {
  registeredAt: string
  /** Highest offline batch sequence the server had accepted at last contact. */
  serverBatchSeq: number
}

export interface StoredSession {
  user: Me
  savedAt: string
}

export class DeviceDb extends Dexie {
  kv!: EntityTable<MetaRow, 'key'>

  constructor() {
    super('invtrack-device')
    this.version(1).stores({ kv: 'key' })
  }
}

export const userDbName = (userId: string) => `invtrack-user-${userId}`

let deviceDb: DeviceDb | null = null
const userDbs = new Map<string, UserDb>()

export function getDeviceDb(): DeviceDb {
  deviceDb ??= new DeviceDb()
  return deviceDb
}

export function getUserDb(userId: string): UserDb {
  let db = userDbs.get(userId)
  if (!db) {
    db = new UserDb(userId)
    userDbs.set(userId, db)
  }
  return db
}

/** Close and forget all open handles (used on sign-out and by tests). */
export function closeAll(): void {
  for (const db of userDbs.values()) db.close()
  userDbs.clear()
  deviceDb?.close()
  deviceDb = null
}

// ------------------------------------------------------------------ errors

export class OfflineStorageError extends Error {
  readonly reason: 'quota' | 'unavailable' | 'other'
  constructor(reason: 'quota' | 'unavailable' | 'other', message: string, options?: { cause?: unknown }) {
    super(message, options)
    this.name = 'OfflineStorageError'
    this.reason = reason
  }
}

/** Translate IndexedDB / Dexie failures into a message a warehouse user can act on. */
export function storageError(err: unknown): OfflineStorageError {
  if (err instanceof OfflineStorageError) return err
  const name = (err as { name?: string; inner?: { name?: string } })?.name ?? ''
  const inner = (err as { inner?: { name?: string } })?.inner?.name ?? ''
  if (name === 'QuotaExceededError' || inner === 'QuotaExceededError') {
    return new OfflineStorageError('quota', 'This device has run out of storage for offline data. Synchronize, then free up space (e.g. clear the offline cache) and try again. Nothing was saved.', { cause: err })
  }
  if (name === 'MissingAPIError' || name === 'InvalidStateError' || name === 'DatabaseClosedError' || name === 'OpenFailedError') {
    return new OfflineStorageError('unavailable', 'Offline storage is not available in this browser (private mode or blocked site data). Offline work cannot be saved on this device.', { cause: err })
  }
  return new OfflineStorageError('other', `Offline storage failed: ${err instanceof Error ? err.message : String(err)}`, { cause: err })
}

/** Run a storage operation, converting failures to OfflineStorageError. */
export async function guarded<T>(fn: () => Promise<T>): Promise<T> {
  try {
    return await fn()
  } catch (err) {
    throw storageError(err)
  }
}
