/**
 * Local sign-out. The read cache of the user is deleted. Unsynchronized transactions are
 * NOT deleted (that would silently lose work): they stay in that user's own database and are
 * synchronized only after the SAME user signs in again online. A user with nothing pending
 * has their whole local database removed.
 */

import Dexie from 'dexie'

import { clearCache } from './cache'
import { closeAll, getUserDb, UNSYNCED, userDbName } from './db'
import { forgetSession } from './device'

export async function signOutLocal(userId: string): Promise<{ keptUnsynced: number }> {
  const db = getUserDb(userId)
  const keptUnsynced = await db.outbox.where('status').anyOf(UNSYNCED).count()
  if (keptUnsynced > 0) {
    await clearCache(db)
  }
  await forgetSession()
  closeAll()
  if (keptUnsynced === 0) await Dexie.delete(userDbName(userId))
  return { keptUnsynced }
}

/** Number of unsynchronized transactions of a user (for the sign-out warning). */
export async function pendingFor(userId: string): Promise<number> {
  return getUserDb(userId).outbox.where('status').anyOf(UNSYNCED).count()
}
