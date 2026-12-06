import { useOnlineStatus } from '@/hooks/use-online-status'

import { ApiError } from './client'
import { useHealth } from './health'

export type BackendState = 'checking' | 'connected' | 'unreachable' | 'offline'

export function useBackendState(): BackendState {
  const online = useOnlineStatus()
  const health = useHealth()
  if (!online) return 'offline'
  if (health.isPending) return 'checking'
  if (health.isError) return 'unreachable'
  return 'connected'
}


export function describeApiError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.kind === 'timeout') return 'The server took too long to respond.'
    if (err.isUnreachable) return 'The API server could not be reached. Check that it is running.'
    return `The server responded with an error (${err.status}).`
  }
  return 'Unexpected error.'
}
