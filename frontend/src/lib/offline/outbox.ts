/**
 * The outbox: transactions recorded on this device that the server has not decided yet.
 *
 * Every item gets a client-generated UUID that is ALSO its Idempotency-Key, so however often
 * it is sent, the server applies it at most once. Items are never silently removed: they stay
 * until the user explicitly discards one, and refused items keep their original data.
 */

import type { OpType } from '@/lib/api/types'

import { getUserDb, guarded, type LocalStatus, OfflineStorageError, type OutboxItem, UNSYNCED, type UserDb } from './db'
import { loadDevice } from './device'

export interface NewOperation {
  opType: OpType
  payload: Record<string, unknown>
  label: string
  warehouseId?: string | null
  dependsOn?: string[]
  issuedCodes?: string[]
}

let lastSeq = 0
/** Creation order: milliseconds × 1000 plus a counter, so items queued in the same
 *  millisecond (e.g. a scan and its pick) keep the order they were recorded in. */
export function nextSeq(now = Date.now()): number {
  lastSeq = Math.max(lastSeq + 1, now * 1000)
  return lastSeq
}

export async function enqueue(userId: string, op: NewOperation, opts: { id?: string; retryOf?: string } = {}): Promise<OutboxItem> {
  const device = await loadDevice()
  if (!device) throw new OfflineStorageError('other', 'Register this device for offline work first (Sync Center).')
  const now = new Date().toISOString()
  const item: OutboxItem = {
    id: opts.id ?? crypto.randomUUID(),
    opType: op.opType,
    payload: op.payload,
    dependsOn: [...new Set(op.dependsOn ?? [])],
    userId,
    deviceId: device.id,
    deviceCode: device.code,
    warehouseId: op.warehouseId ?? null,
    label: op.label,
    seq: nextSeq(),
    issuedCodes: op.issuedCodes ?? [],
    createdAt: now,
    updatedAt: now,
    status: 'PENDING',
    attempts: 0,
    nextAttemptAt: null,
    lastAttemptAt: null,
    lastError: null,
    blockedTerminal: false,
    server: null,
    retryOf: opts.retryOf ?? null,
  }
  await guarded(() => getUserDb(userId).outbox.add(item))
  requestBackgroundSync()
  return item
}

export async function listOutbox(db: UserDb, statuses?: LocalStatus[]): Promise<OutboxItem[]> {
  const rows = statuses ? await db.outbox.where('status').anyOf(statuses).toArray() : await db.outbox.toArray()
  return rows.sort((a, b) => a.seq - b.seq)
}

export async function unsyncedCount(db: UserDb): Promise<number> {
  return db.outbox.where('status').anyOf(UNSYNCED).count()
}

/** Make a FAILED or BLOCKED item eligible again now (manual retry). */
export async function retryNow(db: UserDb, id: string): Promise<void> {
  await guarded(() => db.transaction('rw', db.outbox, async () => {
    const it = await db.outbox.get(id)
    if (!it || !['FAILED', 'BLOCKED', 'PENDING'].includes(it.status)) return
    await db.outbox.update(id, { status: 'PENDING', attempts: 0, nextAttemptAt: null, blockedTerminal: false, lastError: null, updatedAt: new Date().toISOString() })
  }))
}

/** Re-enter a refused (non-dispatch) transaction as a NEW transaction with the same data.
 *  The refused one stays on record; dispatches are never re-entered automatically. */
export async function reenter(db: UserDb, id: string): Promise<OutboxItem> {
  const it = await guarded(() => db.outbox.get(id))
  if (!it || !['REJECTED', 'CONFLICT'].includes(it.status)) throw new OfflineStorageError('other', 'Only refused transactions can be re-entered.')
  if (it.opType === 'dispatch.record') throw new OfflineStorageError('other', 'A refused dispatch cannot be re-entered. A supervisor must review it; prepare a new dispatch online if needed.')
  if (it.issuedCodes.length) throw new OfflineStorageError('other', 'This inspection issued batch codes; record it again with new codes instead.')
  return enqueue(it.userId, { opType: it.opType, payload: it.payload, label: it.label, warehouseId: it.warehouseId, dependsOn: [] }, { retryOf: it.id })
}

/** Explicitly discard an item that the server has not accepted (user confirmed). */
export async function discard(db: UserDb, id: string): Promise<void> {
  await guarded(() => db.transaction('rw', db.outbox, db.syncLog, async () => {
    const it = await db.outbox.get(id)
    if (!it || it.status === 'SYNCING' || it.status === 'SYNCED') return
    await db.outbox.delete(id)
    await db.syncLog.add({ at: new Date().toISOString(), trigger: 'user', outcome: 'discarded', sent: 0, accepted: 0, rejected: 0, conflicts: 0, blocked: 0, failed: 0, message: `Discarded ${it.label} (${it.id}, was ${it.status})` })
  }))
}

/** Ask the service worker for a Background Sync event where the browser supports it. The
 *  foreground engine (online event, resume, timer, manual button) is the reliable path. */
export function requestBackgroundSync(): void {
  try {
    void navigator.serviceWorker?.ready
      .then((reg) => (reg as ServiceWorkerRegistration & { sync?: { register(tag: string): Promise<void> } }).sync?.register('invtrack-sync'))
      .catch(() => undefined)
  } catch {
    /* not supported */
  }
}
