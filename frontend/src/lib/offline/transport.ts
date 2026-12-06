/** The real network side of the sync engine (the engine itself is transport-agnostic). */

import { api, restoreSession } from '@/lib/api/client'
import type { DeviceOut, PullOut, PushOut } from '@/lib/api/types'
import { getAccessToken } from '@/lib/auth/token'

import type { OutboxItem } from './db'
import type { SyncTransport } from './sync'

export function toWire(it: OutboxItem) {
  return {
    id: it.id,
    op_type: it.opType,
    payload: it.payload,
    depends_on: it.dependsOn,
    client_created_at: it.createdAt,
  }
}

export const liveTransport: SyncTransport = {
  isBrowserOnline: () => navigator.onLine,
  health: async () => {
    await api.get('/health')
  },
  // With a live access token the push itself refreshes on 401; without one (offline mode)
  // the session must be restored first. A rejected refresh means "sign in again".
  ensureSession: async () => (getAccessToken() ? 'ok' : restoreSession()),
  device: (id) => api.get<DeviceOut>(`/sync/devices/${id}`),
  push: (deviceId, items) => api.post<PushOut>('/sync/push', { device_id: deviceId, operations: items.map(toWire) }),
  pull: () => api.get<PullOut>('/sync/pull'),
}
