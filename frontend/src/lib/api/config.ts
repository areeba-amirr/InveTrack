/** API configuration from build-time environment (see frontend/.env.example). */

const rawBase = import.meta.env.VITE_API_BASE_URL?.trim() || '/api/v1'

/** Base URL for the versioned API, without trailing slash. Relative in dev (proxied). */
export const API_BASE_URL = rawBase.replace(/\/+$/, '')

const timeout = Number(import.meta.env.VITE_API_TIMEOUT_MS)
export const API_TIMEOUT_MS = Number.isFinite(timeout) && timeout > 0 ? timeout : 15_000
