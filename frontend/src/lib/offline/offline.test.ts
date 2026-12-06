/**
 * Offline storage and synchronization engine (Phase 7), against a real IndexedDB
 * implementation (fake-indexeddb) and a scripted server.
 */

import Dexie from 'dexie'
import { IDBFactory, IDBKeyRange } from 'fake-indexeddb'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/client'
import type { DeviceOut, Me, OperationResult, OpType, PullOut, PushOut } from '@/lib/api/types'

import { applyPull, isStale, LAST_PULL, pullMeta, STALE_AFTER_MS } from './cache'
import { closeAll, getUserDb, OfflineStorageError, type OutboxItem, storageError, userDbName } from './db'
import { businessYYMMDD, forgetDevice, lastSession, loadDevice, OFFLINE_SESSION_DAYS, rememberSession, reserveBatchCodes, saveDevice } from './device'
import { discard, enqueue, nextSeq, reenter, retryNow } from './outbox'
import { signOutLocal } from './session'
import { backoffMs, MAX_ATTEMPTS, runSync, selectDue, type SyncTransport, syncOnce } from './sync'
import { toWire } from './transport'

const USER = '11111111-1111-4111-8111-111111111111'
const OTHER = '22222222-2222-4222-8222-222222222222'

const device: DeviceOut = {
  id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd', code: 'D007', name: 'Dock tablet', is_active: true, registered_by: null,
  registered_at: '2026-11-27T05:00:00Z', last_seen_at: null, last_sync_at: null, last_batch_seq: 0, deactivated_at: null, version: 1,
}

const me = { id: USER, email: 'staff@test.local', full_name: 'Staff', role: { id: 'r', code: 'WAREHOUSE_STAFF', name: 'Warehouse Staff' }, permissions: ['offline.use'], all_warehouses: false, warehouses: [], last_login_at: null } as unknown as Me

const emptyPull = (): PullOut => ({
  server_time: '2026-11-27T06:00:00Z', user_id: USER, warehouse_id: null, products: [{ id: 'p1', sku: 'OR1', name: 'Orange', track_crates: true, track_weight: true, is_active: true }],
  grades: [], warehouses: [], locations: [], batches: [], balances: [], purchase_orders: [], inspection_lines: [], picking_tasks: [], dispatchable: [], truncated: [],
})

type Decide = (op: ReturnType<typeof toWire>) => Partial<OperationResult> & { status: OperationResult['status'] }

/** Scripted server: records every pushed operation id and answers per `decide`. */
function server(decide: Decide = () => ({ status: 'ACCEPTED' })) {
  const pushed: string[][] = []
  const t: SyncTransport & { online: boolean; healthy: boolean; session: 'ok' | 'rejected' | 'unreachable'; pushError: unknown; pushed: string[][]; pulls: number } = {
    online: true, healthy: true, session: 'ok', pushError: null, pushed, pulls: 0,
    isBrowserOnline: () => t.online,
    health: async () => { if (!t.healthy) throw new ApiError('network', 0, 'down') },
    ensureSession: async () => t.session,
    device: async () => device,
    push: async (_deviceId, items) => {
      if (t.pushError) throw t.pushError
      const ops = items.map(toWire)
      pushed.push(ops.map((o) => o.id))
      const results = ops.map((o) => ({ id: o.id, op_type: o.op_type, replayed: false, http_status: 200, error_code: null, message: null, conflict_type: null, entity_type: null, entity_id: null, result: null, processed_at: '2026-11-27T06:00:00Z', ...decide(o) }) as OperationResult)
      return { device, results, server_time: '2026-11-27T06:00:00Z' } satisfies PushOut
    },
    pull: async () => { t.pulls += 1; return emptyPull() },
  }
  return t
}

const put = (label: string, extra: Partial<Parameters<typeof enqueue>[1]> = {}) =>
  enqueue(USER, { opType: 'putaway.record' as OpType, payload: { batch_id: 'b1', lines: [{ location_id: 'l1', crates: 1, kg: '20' }] }, label, ...extra })

beforeEach(async () => {
  closeAll()
  Dexie.dependencies.indexedDB = new IDBFactory()
  Dexie.dependencies.IDBKeyRange = IDBKeyRange
  await saveDevice(device)
})
afterEach(() => {
  closeAll()
  vi.useRealTimers()
})

// =========================================================================== A. storage

describe('offline storage', () => {
  it('initializes the per-user database with every store', async () => {
    const db = getUserDb(USER)
    await db.open()
    expect(db.name).toBe(userDbName(USER))
    expect(db.tables.map((t) => t.name).sort()).toEqual(
      ['balances', 'batches', 'dispatchable', 'grades', 'inspectionLines', 'locations', 'meta', 'outbox', 'pickingTasks', 'products', 'purchaseOrders', 'syncLog', 'warehouses'],
    )
  })

  it('persists queued transactions across a restart', async () => {
    const it1 = await put('Putaway A')
    closeAll()
    const again = await getUserDb(USER).outbox.get(it1.id)
    expect(again?.label).toBe('Putaway A')
    expect(again?.status).toBe('PENDING')
  })

  it('creates transactions with unique ids tied to user, device and time', async () => {
    const items = await Promise.all(Array.from({ length: 200 }, (_, i) => put(`P${i}`)))
    expect(new Set(items.map((i) => i.id)).size).toBe(200)
    for (const it of items) {
      expect(it.id).toMatch(/^[0-9a-f-]{36}$/)
      expect(it.userId).toBe(USER)
      expect(it.deviceId).toBe(device.id)
      expect(it.deviceCode).toBe('D007')
      expect(Date.parse(it.createdAt)).not.toBeNaN()
    }
  })

  it('refuses to queue without a registered device', async () => {
    await forgetDevice()
    await expect(put('x')).rejects.toBeInstanceOf(OfflineStorageError)
    expect(await getUserDb(USER).outbox.count()).toBe(0)
  })

  it('reports storage quota failures clearly and saves nothing', async () => {
    const db = getUserDb(USER)
    vi.spyOn(db.outbox, 'add').mockRejectedValueOnce(new DOMException('full', 'QuotaExceededError'))
    const err = await put('x').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(OfflineStorageError)
    expect((err as OfflineStorageError).reason).toBe('quota')
    expect(await db.outbox.count()).toBe(0)
    expect(storageError({ name: 'MissingAPIError' }).reason).toBe('unavailable')
  })

  it('keeps each user\'s data separate on a shared device', async () => {
    await put('mine')
    await enqueue(OTHER, { opType: 'putaway.record', payload: {}, label: 'theirs' })
    expect((await getUserDb(USER).outbox.toArray()).map((i) => i.label)).toEqual(['mine'])
    expect((await getUserDb(OTHER).outbox.toArray()).map((i) => i.label)).toEqual(['theirs'])
  })
})

describe('device identity and batch codes', () => {
  it('remembers the server-issued device', async () => {
    expect(await loadDevice()).toMatchObject({ id: device.id, code: 'D007' })
  })

  it('issues sequential, unique, device-prefixed batch codes even when requested concurrently', async () => {
    const day = businessYYMMDD()
    const codes = (await Promise.all(Array.from({ length: 20 }, () => reserveBatchCodes('KHI1', 1)))).flat()
    expect(new Set(codes).size).toBe(20)
    expect(codes.every((c) => new RegExp(`^KHI1-D007-${day}-\\d{4}$`).test(c))).toBe(true)
    expect(codes.map((c) => Number(c.slice(-4))).sort((a, b) => a - b)).toEqual(Array.from({ length: 20 }, (_, i) => i + 1))
  })

  it('continues after the highest sequence the server has accepted', async () => {
    await saveDevice({ ...device, last_batch_seq: 41 })
    expect(await reserveBatchCodes('KHI1', 2)).toEqual([`KHI1-D007-${businessYYMMDD()}-0042`, `KHI1-D007-${businessYYMMDD()}-0043`])
  })

  it('stops at 9999 instead of wrapping around', async () => {
    await saveDevice({ ...device, last_batch_seq: 9998 })
    await reserveBatchCodes('KHI1', 1)
    await expect(reserveBatchCodes('KHI1', 1)).rejects.toThrow(/9999/)
  })

  it('uses the Asia/Karachi business date', () => {
    expect(businessYYMMDD(new Date('2026-11-27T20:30:00Z'))).toBe('261128') // 01:30 next day in Karachi
  })
})

describe('offline session and sign-out', () => {
  it('resumes the last user only within the offline limit', async () => {
    await rememberSession(me)
    expect((await lastSession())?.user.id).toBe(USER)
    expect(await lastSession(Date.now() + (OFFLINE_SESSION_DAYS + 1) * 86_400_000)).toBeNull()
  })

  it('sign-out keeps unsynchronized work for its owner but removes the cache', async () => {
    const db = getUserDb(USER)
    await applyPull(db, emptyPull())
    await put('pending')
    await rememberSession(me)
    expect((await signOutLocal(USER)).keptUnsynced).toBe(1)
    const reopened = getUserDb(USER)
    expect(await reopened.outbox.count()).toBe(1)
    expect(await reopened.products.count()).toBe(0)
    expect(await pullMeta(reopened)).toBeNull()
    expect(await lastSession()).toBeNull()
  })

  it('sign-out with nothing pending deletes the user database', async () => {
    await applyPull(getUserDb(USER), emptyPull())
    await signOutLocal(USER)
    expect(await Dexie.exists(userDbName(USER))).toBe(false)
  })
})

describe('read cache', () => {
  it('replaces the snapshot and records when it was taken', async () => {
    const db = getUserDb(USER)
    await applyPull(db, emptyPull())
    await applyPull(db, { ...emptyPull(), products: [] })
    expect(await db.products.count()).toBe(0)
    const meta = await pullMeta(db)
    expect(meta?.serverTime).toBe('2026-11-27T06:00:00Z')
    expect(isStale(meta)).toBe(false)
    expect(isStale(meta, Date.now() + STALE_AFTER_MS + 1)).toBe(true)
    expect((await db.meta.get(LAST_PULL))?.key).toBe(LAST_PULL)
  })
})

// =========================================================================== B. connectivity

describe('connectivity', () => {
  it('does nothing while the browser is offline', async () => {
    const t = server()
    t.online = false
    await put('a')
    const r = await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(r.outcome).toBe('offline')
    expect(t.pushed).toEqual([])
    expect((await getUserDb(USER).outbox.toArray())[0].status).toBe('PENDING')
  })

  it('keeps work pending when the network is up but the backend is not', async () => {
    const t = server()
    t.healthy = false
    await put('a')
    expect((await runSync(getUserDb(USER), USER, t, { trigger: 'test' })).outcome).toBe('server-unreachable')
    expect(t.pushed).toEqual([])
  })

  it('requires a valid session and never sends work after the session expired', async () => {
    const t = server()
    t.session = 'rejected'
    const it1 = await put('a')
    const r = await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(r.outcome).toBe('auth-required')
    expect(t.pushed).toEqual([])
    expect((await getUserDb(USER).outbox.get(it1.id))?.status).toBe('PENDING') // preserved for its owner
  })

  it('goes from offline to online: queued work is sent once the connection returns', async () => {
    const t = server()
    t.online = false
    await put('a')
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    t.online = true
    const r = await runSync(getUserDb(USER), USER, t, { trigger: 'online' })
    expect(r.outcome).toBe('synced')
    expect(r.accepted).toBe(1)
  })

  it('an expired access token during push asks for sign-in and keeps the work', async () => {
    const t = server()
    t.pushError = new ApiError('http', 401, 'expired')
    const it1 = await put('a')
    expect((await runSync(getUserDb(USER), USER, t, { trigger: 'test' })).outcome).toBe('auth-required')
    expect((await getUserDb(USER).outbox.get(it1.id))?.status).toBe('PENDING')
  })

  it('a deactivated device stops synchronization without losing work', async () => {
    const t = server()
    t.pushError = new ApiError('http', 403, 'Device D007 has been deactivated.')
    const it1 = await put('a')
    expect((await runSync(getUserDb(USER), USER, t, { trigger: 'test' })).outcome).toBe('device-inactive')
    expect((await getUserDb(USER).outbox.get(it1.id))?.status).toBe('PENDING')
  })
})

// =========================================================================== C. synchronization

describe('synchronization', () => {
  it('sends pending work, stores the server answer and refreshes the cache', async () => {
    const t = server(() => ({ status: 'ACCEPTED', entity_type: 'putaway', entity_id: 'e1' }))
    const it1 = await put('a')
    const r = await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(r).toMatchObject({ outcome: 'synced', sent: 1, accepted: 1, pulled: true })
    const saved = await getUserDb(USER).outbox.get(it1.id)
    expect(saved?.status).toBe('SYNCED')
    expect(saved?.server?.entity_id).toBe('e1')
    expect(await getUserDb(USER).products.count()).toBe(1)
  })

  it('never re-sends a synchronized transaction (no duplicate submission)', async () => {
    const t = server()
    await put('a')
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    await runSync(getUserDb(USER), USER, t, { trigger: 'test', manual: true })
    expect(t.pushed.flat()).toHaveLength(1)
  })

  it('retries after a network failure with the SAME transaction id (idempotency) and backoff', async () => {
    const t = server()
    t.pushError = new ApiError('network', 0, 'connection reset')
    const it1 = await put('a')
    const db = getUserDb(USER)
    const r = await runSync(db, USER, t, { trigger: 'test' })
    expect(r.outcome).toBe('partial')
    const after = await db.outbox.get(it1.id)
    expect(after).toMatchObject({ status: 'PENDING', attempts: 1, lastError: 'Cannot reach the server' })
    expect(after!.nextAttemptAt! - Date.now()).toBeGreaterThan(1000)
    // not retried automatically before the backoff has elapsed
    t.pushError = null
    await runSync(db, USER, t, { trigger: 'timer' })
    expect(t.pushed).toEqual([])
    // retried once due, with the same id
    await runSync(db, USER, t, { trigger: 'timer', now: () => after!.nextAttemptAt! + 1 })
    expect(t.pushed).toEqual([[it1.id]])
    expect((await db.outbox.get(it1.id))?.status).toBe('SYNCED')
  })

  it('treats server errors (5xx) as delivery failures, not as refusals', async () => {
    const t = server()
    t.pushError = new ApiError('http', 503, 'unavailable')
    const it1 = await put('a')
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect((await getUserDb(USER).outbox.get(it1.id))?.status).toBe('PENDING')
  })

  it('stops automatic retries after MAX_ATTEMPTS and allows a manual retry', async () => {
    const t = server()
    t.pushError = new ApiError('timeout', 0, null)
    const db = getUserDb(USER)
    const it1 = await put('a')
    let clock = Date.now()
    for (let i = 0; i < MAX_ATTEMPTS; i += 1) {
      await runSync(db, USER, t, { trigger: 'timer', now: () => clock })
      clock += 10 * 60_000
    }
    expect((await db.outbox.get(it1.id))?.status).toBe('FAILED')
    await runSync(db, USER, t, { trigger: 'timer', now: () => clock })
    expect((await db.outbox.get(it1.id))?.attempts).toBe(MAX_ATTEMPTS) // no more automatic tries
    t.pushError = null
    await retryNow(db, it1.id)
    await runSync(db, USER, t, { trigger: 'manual', manual: true })
    expect((await db.outbox.get(it1.id))?.status).toBe('SYNCED')
  })

  it('backoff grows exponentially and is capped', () => {
    expect(backoffMs(1, 0)).toBe(2_000)
    expect(backoffMs(3, 0)).toBe(8_000)
    expect(backoffMs(30, 0)).toBe(300_000)
  })

  it('sends dependent transactions after their parent, in order', async () => {
    const t = server()
    const parent = await enqueue(USER, { opType: 'inspection.record', payload: {}, label: 'insp' })
    const child = await put('put', { dependsOn: [parent.id] })
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(t.pushed).toEqual([[parent.id, child.id]])
  })

  it('keeps recording order even within the same millisecond', async () => {
    const t = server()
    const ids = []
    for (let i = 0; i < 30; i += 1) ids.push((await put(`p${i}`)).id)
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(t.pushed.flat()).toEqual(ids)
    const a = nextSeq(0)
    expect(nextSeq(0)).toBeGreaterThan(a) // strictly increasing even if the clock does not move
  })

  it('holds a child back while its parent waits for a retry', async () => {
    const db = getUserDb(USER)
    const parent = await enqueue(USER, { opType: 'inspection.record', payload: {}, label: 'insp' })
    await db.outbox.update(parent.id, { nextAttemptAt: Date.now() + 60_000 })
    await put('put', { dependsOn: [parent.id] })
    expect(await selectDue(db, USER, Date.now(), false)).toEqual([])
  })

  it('handles a partially successful batch item by item', async () => {
    const answers: OperationResult['status'][] = ['ACCEPTED', 'REJECTED', 'CONFLICT', 'BLOCKED']
    let i = 0
    const t = server(() => ({ status: answers[i++], message: 'reason', conflict_type: answers[i - 1] === 'CONFLICT' ? 'INSUFFICIENT_STOCK' : null }))
    const items = [await put('a'), await put('b'), await put('c'), await put('d')]
    const r = await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(r).toMatchObject({ accepted: 1, rejected: 1, conflicts: 1, blocked: 1 })
    const st = await Promise.all(items.map((x) => getUserDb(USER).outbox.get(x.id)))
    expect(st.map((s) => s?.status)).toEqual(['SYNCED', 'REJECTED', 'CONFLICT', 'BLOCKED'])
    expect(st[2]?.server?.conflict_type).toBe('INSUFFICIENT_STOCK')
  })

  it('never re-sends refused transactions', async () => {
    const t = server(() => ({ status: 'REJECTED', message: 'no permission' }))
    await put('a')
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    await runSync(getUserDb(USER), USER, t, { trigger: 'test', manual: true })
    expect(t.pushed.flat()).toHaveLength(1)
  })

  it('blocks children of a refused parent locally and does not send them', async () => {
    const t = server((o) => (o.op_type === 'inspection.record' ? { status: 'REJECTED', message: 'bad codes' } : { status: 'ACCEPTED' }))
    const db = getUserDb(USER)
    const parent = await enqueue(USER, { opType: 'inspection.record', payload: {}, label: 'insp' })
    await runSync(db, USER, t, { trigger: 'test' })
    const child = await put('put', { dependsOn: [parent.id] })
    await runSync(db, USER, t, { trigger: 'test' })
    const c = await db.outbox.get(child.id)
    expect(c).toMatchObject({ status: 'BLOCKED', blockedTerminal: true })
    expect(c?.lastError).toMatch(/rejected/)
    expect(t.pushed.flat()).not.toContain(child.id)
  })

  it('re-sends server-BLOCKED items on the next run', async () => {
    let first = true
    const t = server(() => (first ? { status: 'BLOCKED', message: 'waits' } : { status: 'ACCEPTED' }))
    const it1 = await put('a')
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    first = false
    await runSync(getUserDb(USER), USER, t, { trigger: 'test' })
    expect(t.pushed).toEqual([[it1.id], [it1.id]])
    expect((await getUserDb(USER).outbox.get(it1.id))?.status).toBe('SYNCED')
  })

  it('recovers items left SYNCING by an interrupted run and re-sends them with the same id', async () => {
    const t = server()
    const it1 = await put('a')
    await getUserDb(USER).outbox.update(it1.id, { status: 'SYNCING' })
    await runSync(getUserDb(USER), USER, t, { trigger: 'start' })
    expect(t.pushed).toEqual([[it1.id]])
  })

  it('never sends another user\'s transactions', async () => {
    const t = server()
    const db = getUserDb(USER)
    const foreign: OutboxItem = { ...(await put('a')), id: crypto.randomUUID(), userId: OTHER, seq: nextSeq() }
    await db.outbox.add(foreign)
    await runSync(db, USER, t, { trigger: 'test' })
    expect(t.pushed.flat()).not.toContain(foreign.id)
  })

  it('runs only one synchronization at a time', async () => {
    const t = server()
    await put('a')
    const [a, b] = await Promise.all([syncOnce(getUserDb(USER), USER, t, { trigger: 'x' }), syncOnce(getUserDb(USER), USER, t, { trigger: 'y' })])
    expect(a).toBe(b)
    expect(t.pushed).toHaveLength(1)
  })
})

// =========================================================================== D. conflicts

describe('conflict handling on the device', () => {
  it('keeps the original data of a conflict and allows an explicit re-entry as a new transaction', async () => {
    const t = server(() => ({ status: 'CONFLICT', conflict_type: 'LOCATION_INVALID', message: 'Location inactive' }))
    const db = getUserDb(USER)
    const it1 = await put('a')
    await runSync(db, USER, t, { trigger: 'test' })
    const c = await db.outbox.get(it1.id)
    expect(c).toMatchObject({ status: 'CONFLICT', payload: it1.payload })
    const again = await reenter(db, it1.id)
    expect(again.id).not.toBe(it1.id)
    expect(again).toMatchObject({ retryOf: it1.id, status: 'PENDING', payload: it1.payload })
    expect((await db.outbox.get(it1.id))?.status).toBe('CONFLICT') // the refused one stays on record
  })

  it('never re-enters or replays a refused dispatch', async () => {
    const t = server(() => ({ status: 'CONFLICT', conflict_type: 'DISPATCH_REJECTED', message: 'stock gone' }))
    const db = getUserDb(USER)
    const d = await enqueue(USER, { opType: 'dispatch.record', payload: { dispatch: { order_id: 'o1' } }, label: 'dispatch' })
    await runSync(db, USER, t, { trigger: 'test' })
    await expect(reenter(db, d.id)).rejects.toThrow(/dispatch/)
    await runSync(db, USER, t, { trigger: 'test', manual: true })
    expect(t.pushed.flat().filter((x) => x === d.id)).toHaveLength(1)
  })

  it('discards only on explicit request, logs it, and never discards synchronized work', async () => {
    const t = server()
    const db = getUserDb(USER)
    const keep = await put('synced')
    await runSync(db, USER, t, { trigger: 'test' })
    const drop = await put('mistake')
    await discard(db, drop.id)
    await discard(db, keep.id)
    expect(await db.outbox.get(drop.id)).toBeUndefined()
    expect((await db.outbox.get(keep.id))?.status).toBe('SYNCED')
    expect((await db.syncLog.toArray()).some((l) => l.outcome === 'discarded' && l.message?.includes(drop.id))).toBe(true)
  })
})
