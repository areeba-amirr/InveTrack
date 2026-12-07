/**
 * Typed fetch wrapper for the FastAPI backend.
 *
 * - Base URL comes from VITE_API_BASE_URL (no hardcoded hosts).
 * - Sends the in-memory access token. On a 401 it refreshes the session once (single-flight,
 *   coordinated across tabs) and retries the request.
 * - Every state-changing request carries an Idempotency-Key (UUID). Callers that may retry
 *   the same user action must pass the SAME key.
 * - Network failures and timeouts become ApiError with `kind` set, so the UI can tell
 *   "server unreachable" apart from "server rejected the request".
 */

import { getAccessToken, setSession } from '@/lib/auth/token'

import { API_BASE_URL, API_TIMEOUT_MS } from './config'
import type { TokenResponse } from './types'

export type ApiErrorKind = 'network' | 'timeout' | 'http'

export interface FieldError {
  field: string
  message: string
}

export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status: number
  readonly detail: unknown
  readonly requestId: string | null
  /** Field the server blamed (domain errors), if any. */
  readonly field: string | null

  constructor(kind: ApiErrorKind, status: number, detail: unknown, requestId: string | null = null, field: string | null = null) {
    super(messageFor(kind, status, detail))
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
    this.detail = detail
    this.requestId = requestId
    this.field = field
  }

  /** True when the backend could not be reached at all (incl. dev-proxy gateway errors). */
  get isUnreachable(): boolean {
    return this.kind !== 'http' || this.status === 502 || this.status === 503 || this.status === 504
  }

  /** Field-level errors from either a domain error or FastAPI request validation. */
  get fieldErrors(): FieldError[] {
    if (this.field && typeof this.detail === 'string') return [{ field: this.field, message: this.detail }]
    if (Array.isArray(this.detail)) {
      return this.detail.flatMap((d: { loc?: unknown[]; msg?: string }) => {
        const loc = Array.isArray(d.loc) ? d.loc.filter((p) => p !== 'body') : []
        return loc.length ? [{ field: String(loc[0]), message: cleanPydanticMessage(d.msg ?? 'Invalid value') }] : []
      })
    }
    return []
  }
}

function cleanPydanticMessage(msg: string): string {
  return msg.replace(/^Value error, /, '')
}

function messageFor(kind: ApiErrorKind, status: number, detail: unknown): string {
  if (kind === 'network') return 'Cannot reach the server'
  if (kind === 'timeout') return 'The server took too long to respond'
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return cleanPydanticMessage(String(detail[0].msg))
  return `Request failed (${status})`
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

interface RequestOptions {
  body?: unknown
  idempotencyKey?: string
  signal?: AbortSignal
  /** Internal: skip auth handling (used by auth endpoints themselves). */
  noAuthRetry?: boolean
}

async function rawFetch(method: Method, path: string, opts: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const binary = opts.body instanceof Blob
  if (opts.body !== undefined) headers['Content-Type'] = binary ? (opts.body as Blob).type || 'application/octet-stream' : 'application/json'
  if (method !== 'GET') headers['Idempotency-Key'] = opts.idempotencyKey ?? crypto.randomUUID()
  const token = getAccessToken()
  if (token) headers.Authorization = `Bearer ${token}`

  const timeoutSignal = AbortSignal.timeout(API_TIMEOUT_MS)
  const signal = opts.signal ? AbortSignal.any([opts.signal, timeoutSignal]) : timeoutSignal
  try {
    return await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      body: opts.body === undefined ? undefined : binary ? (opts.body as Blob) : JSON.stringify(opts.body),
      signal,
      credentials: 'include',
    })
  } catch (err) {
    if (opts.signal?.aborted) throw err // caller cancelled (e.g. React Query): not an error state
    if (timeoutSignal.aborted) throw new ApiError('timeout', 0, null)
    throw new ApiError('network', 0, err instanceof Error ? err.message : String(err))
  }
}

async function toError(res: Response): Promise<ApiError> {
  let detail: unknown = res.statusText
  let field: string | null = null
  try {
    const data = (await res.json()) as { detail?: unknown; field?: string }
    detail = data.detail ?? data
    field = data.field ?? null
  } catch {
    /* non-JSON error body (e.g. proxy error page) */
  }
  return new ApiError('http', res.status, detail, res.headers.get('X-Request-ID'), field)
}

// ------------------------------------------------------------------ session refresh

/** Result of trying to refresh the session: the server may be unreachable (offline), which
 *  is NOT the same as the server rejecting the session. */
export type RefreshOutcome = 'ok' | 'rejected' | 'unreachable'

let refreshInFlight: Promise<RefreshOutcome> | null = null

async function doRefresh(): Promise<RefreshOutcome> {
  let res: Response
  try {
    res = await rawFetch('POST', '/auth/refresh', { noAuthRetry: true })
  } catch {
    return 'unreachable' // network down or timeout: keep the session state as it is
  }
  if (res.status === 502 || res.status === 503 || res.status === 504) return 'unreachable'
  if (!res.ok) {
    setSession(null)
    return 'rejected'
  }
  setSession((await res.json()) as TokenResponse)
  return 'ok'
}

/**
 * Refresh the session once, even if many requests (or several tabs) hit 401 together.
 * Tabs share the refresh cookie, so the Web Locks API serializes refreshes across tabs.
 */
export function restoreSession(): Promise<RefreshOutcome> {
  if (!refreshInFlight) {
    const run = async (): Promise<RefreshOutcome> => {
      try {
        return navigator.locks ? await navigator.locks.request('invtrack-refresh', doRefresh) : await doRefresh()
      } catch {
        return 'unreachable'
      }
    }
    refreshInFlight = run().finally(() => {
      refreshInFlight = null
    })
  }
  return refreshInFlight
}

export async function refreshSession(): Promise<boolean> {
  return (await restoreSession()) === 'ok'
}

async function request<T>(method: Method, path: string, opts: RequestOptions = {}): Promise<T> {
  // Retries must reuse the same idempotency key so the server can de-duplicate.
  const key = method === 'GET' ? undefined : (opts.idempotencyKey ?? crypto.randomUUID())
  let res = await rawFetch(method, path, { ...opts, idempotencyKey: key })
  if (res.status === 401 && !opts.noAuthRetry && getAccessToken() !== null) {
    if (await refreshSession()) res = await rawFetch(method, path, { ...opts, idempotencyKey: key })
  }
  if (!res.ok) throw await toError(res)
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

type QueryValue = string | number | boolean | null | undefined
/** Arrays become repeated parameters (`status=A&status=B`), as FastAPI list queries expect. */
export type Query = Record<string, QueryValue | readonly string[]>

export function withQuery(path: string, query?: Query): string {
  if (!query) return path
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (Array.isArray(v)) v.forEach((item) => params.append(k, item))
    else if (v !== undefined && v !== null && v !== '') params.set(k, String(v))
  }
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

/** Authenticated binary download (PDF labels, barcode SVGs) with the same refresh-and-retry. */
async function blob(path: string, query?: Query, signal?: AbortSignal): Promise<Blob> {
  const url = withQuery(path, query)
  let res = await rawFetch('GET', url, { signal })
  if (res.status === 401 && getAccessToken() !== null && (await refreshSession())) res = await rawFetch('GET', url, { signal })
  if (!res.ok) throw await toError(res)
  return res.blob()
}

export const api = {
  blob,
  get: <T>(path: string, query?: Query, signal?: AbortSignal) => request<T>('GET', withQuery(path, query), { signal }),
  post: <T>(path: string, body?: unknown, idempotencyKey?: string) => request<T>('POST', path, { body, idempotencyKey }),
  put: <T>(path: string, body?: unknown, idempotencyKey?: string) => request<T>('PUT', path, { body, idempotencyKey }),
  patch: <T>(path: string, body?: unknown, idempotencyKey?: string) => request<T>('PATCH', path, { body, idempotencyKey }),
  delete: <T>(path: string, idempotencyKey?: string) => request<T>('DELETE', path, { idempotencyKey }),
  /** Send a file (e.g. a product photo) as the request body, with its own content type. */
  upload: <T>(path: string, file: Blob, idempotencyKey?: string) => request<T>('PUT', path, { body: file, idempotencyKey }),
  /** Auth endpoints: no automatic refresh-and-retry. */
  auth: <T>(path: string, body?: unknown) => request<T>('POST', path, { body, noAuthRetry: true }),
}
