import type { FieldValues, Path, UseFormSetError } from 'react-hook-form'
import { toast } from 'sonner'

import { ApiError } from '@/lib/api/client'
import { describeApiError } from '@/lib/api/status'

/**
 * Show server-side validation on the form: errors for known fields go to their inputs;
 * anything else is returned as a form-level message (null if every error was placed).
 */
export function applyServerErrors<F extends FieldValues>(err: unknown, setError: UseFormSetError<F>, fields: readonly string[]): string | null {
  if (!(err instanceof ApiError) || err.kind !== 'http' || err.isUnreachable) return describeApiError(err)
  const placed = err.fieldErrors.filter((f) => fields.includes(f.field))
  for (const f of placed) setError(f.field as Path<F>, { type: 'server', message: f.message })
  return placed.length > 0 ? null : err.message
}

export function errorMessage(err: unknown): string {
  return err instanceof ApiError && err.kind === 'http' && !err.isUnreachable ? err.message : describeApiError(err)
}

export function toastError(err: unknown, title = 'Action failed') {
  toast.error(title, { description: errorMessage(err) })
}

/** '' -> null for optional text inputs. */
export const nullable = (v: string | undefined | null): string | null => {
  const t = (v ?? '').trim()
  return t === '' ? null : t
}
