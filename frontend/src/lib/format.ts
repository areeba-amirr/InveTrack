/** Display formatting. All business times are shown in the business timezone (ADR-008). */

export const BUSINESS_TIMEZONE = 'Asia/Karachi'

const dateTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: BUSINESS_TIMEZONE,
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

/** e.g. "18 Nov 2026, 14:05" in Asia/Karachi. Returns null for empty input. */
export function formatDateTime(iso: string | null | undefined): string | null {
  if (!iso) return null
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? null : dateTime.format(d)
}

const businessDate = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: '2-digit', month: 'short', year: 'numeric' })

/** Business date "2026-11-18" (already an Asia/Karachi calendar date) -> "18 Nov 2026". */
export function formatBusinessDate(d: string | null | undefined): string | null {
  if (!d) return null
  const dt = new Date(`${d}T00:00:00Z`)
  return Number.isNaN(dt.getTime()) ? d : businessDate.format(dt)
}

/** Today's business date in Asia/Karachi as YYYY-MM-DD. */
export function businessToday(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: BUSINESS_TIMEZONE }).format(new Date())
}

/**
 * Karachi wall-clock "YYYY-MM-DDTHH:mm" (from <input type="datetime-local">) -> ISO UTC string.
 * Pakistan Standard Time is a fixed UTC+05:00 with no daylight saving.
 */
export function karachiLocalToIso(local: string): string {
  return new Date(`${local}:00+05:00`).toISOString()
}

/** ISO instant -> Karachi wall-clock "YYYY-MM-DDTHH:mm" for datetime-local inputs. */
export function isoToKarachiLocal(iso: string): string {
  const d = new Date(new Date(iso).getTime() + 5 * 3600_000)
  return d.toISOString().slice(0, 16)
}
