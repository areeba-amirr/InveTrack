/**
 * Access-token holder. The access token lives in memory only (never localStorage), so it is
 * not readable by other origins or persisted to disk. The long-lived refresh token is an
 * HttpOnly cookie that JavaScript cannot read at all; on page load the session is restored
 * by calling /auth/refresh.
 */

import type { TokenResponse } from '@/lib/api/types'

let accessToken: string | null = null
const sessionListeners = new Set<(session: TokenResponse | null) => void>()

export function getAccessToken(): string | null {
  return accessToken
}

export function setSession(session: TokenResponse | null): void {
  accessToken = session?.access_token ?? null
  for (const listener of sessionListeners) listener(session)
}

/** Notified whenever the session changes (login, refresh, logout, expiry). */
export function onSessionChange(listener: (session: TokenResponse | null) => void): () => void {
  sessionListeners.add(listener)
  return () => sessionListeners.delete(listener)
}
