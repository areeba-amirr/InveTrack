import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef } from 'react'

import { api, type Query } from './client'
import type { Page, Role } from './types'

/** Paginated list query. Keeps the previous page visible while the next one loads. */
export function useList<T>(path: string, query: Query, enabled = true) {
  return useQuery({
    queryKey: [path, query],
    queryFn: ({ signal }) => api.get<Page<T>>(path, query, signal),
    placeholderData: keepPreviousData,
    enabled,
  })
}

/** Load ALL active options for a select (e.g. categories in the product form). */
export function useOptions<T>(path: string, enabled = true, query: Query = {}) {
  return useQuery({
    queryKey: [path, 'options', query],
    queryFn: ({ signal }) => api.get<Page<T>>(path, { is_active: true, page_size: 500, ...query }, signal),
    staleTime: 60_000,
    enabled,
    select: (p) => p.items,
  })
}

/**
 * Stable idempotency key for one user action. The same key is reused when the user retries
 * after a failure, and replaced only after success, so a lost response never creates a
 * duplicate record.
 */
export function useIdempotencyKey() {
  const key = useRef<string>(crypto.randomUUID())
  const current = useCallback(() => key.current, [])
  const rotate = useCallback(() => {
    key.current = crypto.randomUUID()
  }, [])
  return { current, rotate }
}

/** Write mutation that invalidates every query under `invalidate` paths on success. */
export function useWrite<TVars, TResult = unknown>(fn: (vars: TVars, key: string) => Promise<TResult>, invalidate: string[]) {
  const qc = useQueryClient()
  const key = useIdempotencyKey()
  const mutation = useMutation({
    mutationFn: (vars: TVars) => fn(vars, key.current()),
    onSuccess: async () => {
      key.rotate()
      await Promise.all(invalidate.map((p) => qc.invalidateQueries({ queryKey: [p] })))
    },
  })
  return { ...mutation, rotateKey: key.rotate }
}

/** All roles (the roles endpoint is not paginated). */
export function useRoles(enabled = true) {
  return useQuery({
    queryKey: ['/roles'],
    queryFn: ({ signal }) => api.get<Role[]>('/roles', undefined, signal),
    enabled,
    staleTime: 60_000,
  })
}
