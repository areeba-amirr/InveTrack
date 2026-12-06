/**
 * Offline support (Phase 7).
 *
 * - db.ts       Dexie databases: per-device identity, per-user read cache and outbox
 * - device.ts   device registration memory, offline session memory, batch-code counter
 * - outbox.ts   queue transactions (client UUID = Idempotency-Key), retry / re-enter / discard
 * - sync.ts     synchronization engine (dependency order, backoff, per-item results)
 * - cache.ts    replace the read cache from GET /sync/pull; staleness
 * - session.ts  local sign-out (cache wiped, unsynchronized work kept for its owner)
 */
export { OfflineProvider } from './OfflineProvider'
export { useLive, useOffline } from './context'
