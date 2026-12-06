/**
 * Device identity, offline session memory and the offline batch-code counter.
 *
 * Device codes (D001, …) are issued by the server at registration (ADR-002), so two devices
 * can never share a prefix. The batch counter is advanced inside an IndexedDB read-write
 * transaction, so two tabs on the same device cannot hand out the same sequence number.
 */

import type { DeviceOut, Me } from '@/lib/api/types'

import { getDeviceDb, guarded, OfflineStorageError, type StoredDevice, type StoredSession } from './db'

/** How long a user may keep working offline after their last online sign-in (refresh-token lifetime). */
export const OFFLINE_SESSION_DAYS = 14

const DEVICE = 'device'
const SESSION = 'session'
const SEQ = 'batchSeq'
const PENDING_LOGOUT = 'pendingLogout'

export async function loadDevice(): Promise<StoredDevice | null> {
  return guarded(async () => ((await getDeviceDb().kv.get(DEVICE))?.value as StoredDevice | undefined) ?? null)
}

export async function saveDevice(d: DeviceOut): Promise<StoredDevice> {
  return guarded(async () => {
    const db = getDeviceDb()
    return db.transaction('rw', db.kv, async () => {
      const prev = (await db.kv.get(DEVICE))?.value as StoredDevice | undefined
      const stored: StoredDevice = {
        id: d.id,
        code: d.code,
        name: d.name,
        registeredAt: prev?.id === d.id ? prev.registeredAt : d.registered_at,
        serverBatchSeq: Math.max(d.last_batch_seq, prev?.id === d.id ? prev.serverBatchSeq : 0),
      }
      await db.kv.put({ key: DEVICE, value: stored })
      return stored
    })
  })
}

export async function forgetDevice(): Promise<void> {
  await guarded(() => getDeviceDb().kv.bulkDelete([DEVICE, SEQ]))
}

// ------------------------------------------------------------------ session memory

/** Remember the signed-in user's public profile so the app can open offline. */
export async function rememberSession(user: Me): Promise<void> {
  const value: StoredSession = { user, savedAt: new Date().toISOString() }
  await guarded(() => getDeviceDb().kv.put({ key: SESSION, value }))
}

/** The last user who signed in online here and did not sign out, if still within the limit. */
export async function lastSession(now = Date.now()): Promise<StoredSession | null> {
  const s = await guarded(async () => (await getDeviceDb().kv.get(SESSION))?.value as StoredSession | undefined)
  if (!s) return null
  if (now - Date.parse(s.savedAt) > OFFLINE_SESSION_DAYS * 86_400_000) return null
  return s
}

export async function forgetSession(): Promise<void> {
  await guarded(() => getDeviceDb().kv.delete(SESSION))
}

/** A sign-out that happened offline: the server session must be revoked on reconnect. */
export async function setPendingLogout(value: boolean): Promise<void> {
  await guarded(async () => {
    if (value) await getDeviceDb().kv.put({ key: PENDING_LOGOUT, value: true })
    else await getDeviceDb().kv.delete(PENDING_LOGOUT)
  })
}

export async function hasPendingLogout(): Promise<boolean> {
  return guarded(async () => Boolean((await getDeviceDb().kv.get(PENDING_LOGOUT))?.value))
}

// ------------------------------------------------------------------ batch codes

/** Business date (Asia/Karachi) as YYMMDD. */
export function businessYYMMDD(date = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Karachi', year: '2-digit', month: '2-digit', day: '2-digit' }).formatToParts(date)
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? ''
  return `${get('year')}${get('month')}${get('day')}`
}

/**
 * Reserve `count` batch codes `{WAREHOUSE}-{DEVICE}-{YYMMDD}-{SEQ4}` (ADR-002). The sequence
 * never goes backwards: it continues from the higher of the local counter and the highest
 * sequence the server has accepted from this device.
 */
export async function reserveBatchCodes(warehouseCode: string, count: number, date = new Date()): Promise<string[]> {
  if (count < 1) return []
  return guarded(async () => {
    const db = getDeviceDb()
    return db.transaction('rw', db.kv, async () => {
      const device = (await db.kv.get(DEVICE))?.value as StoredDevice | undefined
      if (!device) throw new OfflineStorageError('other', 'Register this device for offline work first.')
      const stored = (await db.kv.get(SEQ))?.value as { deviceId: string; value: number } | undefined
      const current = Math.max(stored?.deviceId === device.id ? stored.value : 0, device.serverBatchSeq)
      if (current + count > 9999) {
        throw new OfflineStorageError('other', `Device ${device.code} has used all 9999 offline batch numbers. Register this browser as a new device.`)
      }
      await db.kv.put({ key: SEQ, value: { deviceId: device.id, value: current + count } })
      const day = businessYYMMDD(date)
      return Array.from({ length: count }, (_, i) => `${warehouseCode}-${device.code}-${day}-${String(current + i + 1).padStart(4, '0')}`)
    })
  })
}
