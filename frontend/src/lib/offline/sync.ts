/**
 * Synchronization engine (foreground; works in every browser).
 *
 * One run:
 *  1. browser online?  2. backend reachable (GET /health)?  3. session valid (refresh if
 *     needed; a rejected session stops the run and keeps the queue for its owner)?
 *  4. recover items left in SYNCING by an interrupted run;
 *  5. pick due items in creation order; an item whose dependency was finally refused is
 *     marked BLOCKED locally and not sent; an item whose dependency is still waiting is
 *     held back;
 *  6. send in chunks to POST /sync/push; the server re-validates everything and answers per
 *     item: ACCEPTED → SYNCED, REJECTED, CONFLICT (supervisor review), BLOCKED;
 *  7. a network/5xx failure puts the chunk back to PENDING with exponential backoff; after
 *     MAX_ATTEMPTS it becomes FAILED (manual retry). Server refusals are never retried;
 *  8. refresh the read cache from GET /sync/pull.
 *
 * Runs are single-flight per tab and serialized across tabs with the Web Locks API.
 */

import { ApiError } from '@/lib/api/client'
import type { DeviceOut, OperationResult, PullOut, PushOut } from '@/lib/api/types'

import { applyPull, LAST_SYNC } from './cache'
import { guarded, type LocalStatus, type OutboxItem, type UserDb } from './db'
import { loadDevice, saveDevice } from './device'

export const CHUNK = 25
export const MAX_ATTEMPTS = 8
const BASE_DELAY_MS = 2_000
const MAX_DELAY_MS = 5 * 60_000

export type SessionCheck = 'ok' | 'rejected' | 'unreachable'

export interface SyncTransport {
  isBrowserOnline(): boolean
  health(): Promise<void>
  ensureSession(): Promise<SessionCheck>
  device(id: string): Promise<DeviceOut>
  push(deviceId: string, items: OutboxItem[]): Promise<PushOut>
  pull(): Promise<PullOut>
}

export type SyncOutcome =
  | 'synced' // everything due was delivered (some may have been refused by the server)
  | 'nothing' // nothing to send; cache refreshed
  | 'offline'
  | 'server-unreachable'
  | 'auth-required'
  | 'device-missing'
  | 'device-inactive'
  | 'partial' // delivery stopped part-way (network); the rest will be retried
  | 'busy'
  | 'error'

export interface SyncReport {
  outcome: SyncOutcome
  trigger: string
  sent: number
  accepted: number
  rejected: number
  conflicts: number
  blocked: number
  failed: number
  pulled: boolean
  message: string | null
}

export function backoffMs(attempts: number, rand = Math.random()): number {
  const base = Math.min(MAX_DELAY_MS, BASE_DELAY_MS * 2 ** Math.max(0, attempts - 1))
  return Math.round(base * (1 + 0.2 * rand))
}

const FINAL_REFUSAL: LocalStatus[] = ['REJECTED', 'CONFLICT']

function localStatus(r: OperationResult): LocalStatus {
  return r.status === 'ACCEPTED' ? 'SYNCED' : r.status
}

/** Items still SYNCING when a run starts were left by an interrupted run (tab closed while
 *  sending). Re-sending them is safe: the server de-duplicates by transaction id. */
async function recoverStuck(db: UserDb, now: number): Promise<void> {
  await db.outbox.where('status').equals('SYNCING').modify({ status: 'PENDING', updatedAt: new Date(now).toISOString() })
}

/** Items to send now, in order, after local dependency checks. */
export async function selectDue(db: UserDb, userId: string, now: number, manual: boolean): Promise<OutboxItem[]> {
  const all = await db.outbox.orderBy('seq').toArray()
  const byId = new Map(all.map((x) => [x.id, x]))
  const sending = new Set<string>()
  const due: OutboxItem[] = []
  for (const it of all) {
    if (it.userId !== userId) continue // never sent under another user
    const eligible =
      (it.status === 'PENDING' && (manual || !it.nextAttemptAt || it.nextAttemptAt <= now)) ||
      (it.status === 'BLOCKED' && !it.blockedTerminal) ||
      (it.status === 'FAILED' && manual)
    if (!eligible) continue
    let hold = false
    for (const depId of it.dependsOn) {
      const dep = byId.get(depId)
      if (dep && FINAL_REFUSAL.includes(dep.status)) {
        await db.outbox.update(it.id, {
          status: 'BLOCKED', blockedTerminal: true, updatedAt: new Date(now).toISOString(),
          lastError: `Depends on "${dep.label}", which the server ${dep.status === 'CONFLICT' ? 'flagged as a conflict' : 'rejected'}. It will not be sent.`,
        })
        hold = true
        break
      }
      if (dep && dep.status !== 'SYNCED' && !sending.has(depId)) hold = true // parent not ready
    }
    if (hold) continue
    sending.add(it.id)
    due.push(it)
  }
  return due
}

async function markDeliveryFailure(db: UserDb, items: OutboxItem[], message: string, now: number): Promise<number> {
  let failed = 0
  for (const it of items) {
    const attempts = it.attempts + 1
    const giveUp = attempts >= MAX_ATTEMPTS
    if (giveUp) failed += 1
    await db.outbox.update(it.id, {
      status: giveUp ? 'FAILED' : 'PENDING',
      attempts,
      nextAttemptAt: giveUp ? null : now + backoffMs(attempts),
      lastError: message,
      updatedAt: new Date(now).toISOString(),
    })
  }
  return failed
}

async function restore(db: UserDb, items: OutboxItem[], message: string | null): Promise<void> {
  for (const it of items) await db.outbox.update(it.id, { status: 'PENDING', lastError: message })
}

function errorText(err: unknown): string {
  if (err instanceof ApiError) return err.message
  return err instanceof Error ? err.message : String(err)
}

const isDelivery = (err: unknown) => !(err instanceof ApiError) || err.kind !== 'http' || err.status >= 500 || err.status === 429

export async function runSync(db: UserDb, userId: string, t: SyncTransport, opts: { trigger: string; manual?: boolean; now?: () => number } = { trigger: 'manual' }): Promise<SyncReport> {
  const now = opts.now ?? Date.now
  const report: SyncReport = { outcome: 'nothing', trigger: opts.trigger, sent: 0, accepted: 0, rejected: 0, conflicts: 0, blocked: 0, failed: 0, pulled: false, message: null }
  const finish = async (outcome: SyncOutcome, message: string | null = null): Promise<SyncReport> => {
    report.outcome = outcome
    report.message = message
    await guarded(async () => {
      await db.syncLog.add({ at: new Date(now()).toISOString(), trigger: report.trigger, outcome, sent: report.sent, accepted: report.accepted, rejected: report.rejected, conflicts: report.conflicts, blocked: report.blocked, failed: report.failed, message })
      if (outcome === 'synced' || outcome === 'nothing') await db.meta.put({ key: LAST_SYNC, value: new Date(now()).toISOString() })
    })
    return report
  }

  if (!t.isBrowserOnline()) return finish('offline', 'No network connection.')
  try {
    await t.health()
  } catch (err) {
    return finish('server-unreachable', `The server is not reachable: ${errorText(err)}`)
  }
  const session = await t.ensureSession()
  if (session === 'unreachable') return finish('server-unreachable', 'The server is not reachable.')
  if (session === 'rejected') return finish('auth-required', 'Your session has expired. Sign in again to synchronize; your offline work is kept on this device.')

  await guarded(() => recoverStuck(db, now()))
  const device = await loadDevice()
  const due = device ? await guarded(() => selectDue(db, userId, now(), opts.manual ?? false)) : []

  if (device && due.length) {
    try {
      await saveDevice(await t.device(device.id))
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return finish('device-missing', 'This device is no longer registered on the server. Register it again in the Sync Center; queued work is kept.')
      if (isDelivery(err)) return finish('server-unreachable', errorText(err))
      return finish('error', errorText(err))
    }
  }

  let stoppedEarly: SyncOutcome | null = null
  for (let i = 0; i < due.length && !stoppedEarly; i += CHUNK) {
    const chunk = due.slice(i, i + CHUNK)
    const stamp = new Date(now()).toISOString()
    await guarded(() => db.outbox.bulkUpdate(chunk.map((it) => ({ key: it.id, changes: { status: 'SYNCING' as const, lastAttemptAt: stamp, updatedAt: stamp } }))))
    let res: PushOut
    try {
      res = await t.push(device!.id, chunk)
    } catch (err) {
      if (isDelivery(err)) {
        report.failed += await guarded(() => markDeliveryFailure(db, chunk, errorText(err), now()))
        stoppedEarly = 'partial'
        report.message = errorText(err)
        break
      }
      await guarded(() => restore(db, chunk, errorText(err)))
      if (err instanceof ApiError && err.status === 401) return finish('auth-required', 'Your session has expired. Sign in again to synchronize.')
      if (err instanceof ApiError && err.status === 403) return finish('device-inactive', errorText(err))
      return finish('error', errorText(err))
    }
    report.sent += chunk.length
    await guarded(() => db.transaction('rw', db.outbox, async () => {
      for (const r of res.results) {
        const it = await db.outbox.get(r.id)
        if (!it) continue
        const status = localStatus(r)
        await db.outbox.update(r.id, {
          status, server: r, attempts: it.attempts + 1, nextAttemptAt: null,
          lastError: status === 'BLOCKED' ? r.message : null, blockedTerminal: false,
          updatedAt: new Date(now()).toISOString(),
        })
        if (status === 'SYNCED') report.accepted += 1
        else if (status === 'REJECTED') report.rejected += 1
        else if (status === 'CONFLICT') report.conflicts += 1
        else if (status === 'BLOCKED') report.blocked += 1
      }
    }))
    await saveDevice(res.device)
  }

  try {
    await applyPull(db, await t.pull())
    report.pulled = true
  } catch (err) {
    report.message = report.message ?? `Offline data could not be refreshed: ${errorText(err)}`
  }
  if (stoppedEarly) return finish(stoppedEarly, report.message)
  if (!device && (await db.outbox.count())) return finish('device-missing', 'Register this device to synchronize queued work.')
  return finish(report.sent ? 'synced' : 'nothing', report.message)
}

// ------------------------------------------------------------------ single-flight

let inFlight: Promise<SyncReport> | null = null

/** Run at most one synchronization at a time (per tab, and across tabs via Web Locks). */
export function syncOnce(db: UserDb, userId: string, t: SyncTransport, opts: { trigger: string; manual?: boolean }): Promise<SyncReport> {
  if (inFlight) return inFlight
  const go = () => runSync(db, userId, t, opts)
  inFlight = (async () => {
    try {
      if (typeof navigator !== 'undefined' && navigator.locks) {
        return await navigator.locks.request('invtrack-sync', { ifAvailable: true }, async (lock) => {
          if (!lock) return { outcome: 'busy', trigger: opts.trigger, sent: 0, accepted: 0, rejected: 0, conflicts: 0, blocked: 0, failed: 0, pulled: false, message: 'Another tab is synchronizing.' } satisfies SyncReport
          return go()
        })
      }
      return await go()
    } catch (err) {
      return { outcome: 'error', trigger: opts.trigger, sent: 0, accepted: 0, rejected: 0, conflicts: 0, blocked: 0, failed: 0, pulled: false, message: errorText(err) } satisfies SyncReport
    } finally {
      inFlight = null
    }
  })()
  return inFlight
}
