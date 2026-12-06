import { createContext, useContext } from 'react'

import type { Me } from '@/lib/api/types'

/** `offline`: the server is unreachable and the last user signed in on this device resumed
 *  with their cached profile. Only offline features work; the server re-checks everything on
 *  synchronization. */
export type AuthStatus = 'loading' | 'authenticated' | 'anonymous' | 'offline'

export interface AuthContextValue {
  status: AuthStatus
  user: Me | null
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
  /** True if the signed-in user holds the permission (UI hint only; the API enforces). */
  can: (permission: string) => boolean
}

export const AuthContext = createContext<AuthContextValue | null>(null)

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
