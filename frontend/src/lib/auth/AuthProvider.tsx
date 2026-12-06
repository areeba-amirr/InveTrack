import { useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'

import { api, ApiError, refreshSession, restoreSession } from '@/lib/api/client'
import type { Me, TokenResponse } from '@/lib/api/types'
import { hasPendingLogout, lastSession, rememberSession, setPendingLogout } from '@/lib/offline/device'
import { signOutLocal } from '@/lib/offline/session'

import { AuthContext, type AuthContextValue, type AuthStatus } from './auth-context'
import { onSessionChange, setSession } from './token'

/** Refresh shortly before the access token expires so requests rarely see a 401. */
const REFRESH_MARGIN_MS = 60_000
/** While working offline, how often to try to get the online session back. */
const RECONNECT_MS = 20_000

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [user, setUser] = useState<Me | null>(null)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    const unsubscribe = onSessionChange((session: TokenResponse | null) => {
      window.clearTimeout(timer.current)
      if (session) {
        setUser(session.user)
        setStatus('authenticated')
        // Public profile only (name, role, permissions): lets the app open offline later.
        void rememberSession(session.user).catch(() => undefined)
        const delay = Math.max(session.expires_in * 1000 - REFRESH_MARGIN_MS, 10_000)
        timer.current = window.setTimeout(() => void refreshSession(), delay)
      } else {
        setUser(null)
        setStatus('anonymous')
        queryClient.clear() // drop cached data belonging to the previous user
      }
    })
    void (async () => {
      // A sign-out made while offline: revoke the server session (refresh cookie) first, so
      // reopening the app does not silently sign the previous user back in.
      if (await hasPendingLogout().catch(() => false)) {
        try {
          await api.auth('/auth/logout')
          await setPendingLogout(false)
        } catch {
          /* still unreachable: stay signed out locally and retry on the next start */
        }
        setStatus('anonymous')
        return
      }
      // Restore the session from the HttpOnly refresh cookie, if any.
      const outcome = await restoreSession()
      if (outcome === 'rejected') setStatus('anonymous')
      if (outcome === 'unreachable') {
        // Server unreachable (not a rejection): resume the last user in offline mode.
        const s = await lastSession().catch(() => null)
        if (s) {
          setUser(s.user)
          setStatus('offline')
        } else {
          setStatus('anonymous')
        }
      }
    })()
    return () => {
      unsubscribe()
      window.clearTimeout(timer.current)
    }
  }, [queryClient])

  // Offline mode: get the real session back as soon as the server answers again.
  useEffect(() => {
    if (status !== 'offline') return
    const attempt = async () => {
      if (!navigator.onLine) return
      const outcome = await restoreSession()
      if (outcome === 'rejected') {
        toast.warning('Your session has expired', { description: 'Sign in again to synchronize. Work saved on this device is kept for you.' })
      }
    }
    window.addEventListener('online', attempt)
    const id = window.setInterval(() => void attempt(), RECONNECT_MS)
    return () => {
      window.removeEventListener('online', attempt)
      window.clearInterval(id)
    }
  }, [status])

  const login = useCallback(async (email: string, password: string) => {
    const session = await api.auth<TokenResponse>('/auth/login', { email, password })
    await setPendingLogout(false).catch(() => undefined)
    setSession(session)
  }, [])

  const logout = useCallback(async () => {
    const userId = user?.id
    try {
      await api.auth('/auth/logout')
    } catch (err) {
      // Offline: the server session cannot be revoked now; do it on the next start.
      if (err instanceof ApiError && err.isUnreachable) await setPendingLogout(true).catch(() => undefined)
      else throw err
    } finally {
      if (userId) await signOutLocal(userId).catch(() => undefined)
      setSession(null)
    }
  }, [user])

  const value = useMemo<AuthContextValue>(() => {
    const perms = new Set(user?.permissions ?? [])
    return { status, user, login, logout, can: (p: string) => perms.has(p) }
  }, [status, user, login, logout])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
