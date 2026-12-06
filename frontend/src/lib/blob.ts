import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'

import { api, type Query } from '@/lib/api/client'

/** Fetches an authenticated binary (barcode SVG, PDF) and exposes it as an object URL. */
export function useBlobUrl(path: string | null, query?: Query) {
  const q = useQuery({
    queryKey: ['blob', path, query],
    queryFn: ({ signal }) => api.blob(path!, query, signal),
    enabled: !!path,
    staleTime: 5 * 60_000,
  })
  // Derive the URL from the blob; the effect only releases it when the blob changes.
  const url = useMemo(() => (q.data ? URL.createObjectURL(q.data) : null), [q.data])
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  return { url, isLoading: q.isPending && !!path, error: q.error }
}
