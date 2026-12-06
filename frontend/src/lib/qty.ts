/**
 * Exact quantity arithmetic for the UI. Kilograms arrive from the API as decimal strings with
 * up to 3 places; floating point would introduce rounding errors (0.1 + 0.2), so kg values
 * are handled as integer grams (BigInt). Crates are plain integers.
 */

const KG_RE = /^-?\d+(\.\d{1,3})?$/

export function isKg(s: string): boolean {
  return KG_RE.test(s.trim())
}

/** "12.5" -> 12500n grams. Throws on malformed input (validate with isKg first). */
export function toGrams(s: string | null | undefined): bigint {
  if (s === null || s === undefined || s.trim() === '') return 0n
  const t = s.trim()
  if (!KG_RE.test(t)) throw new Error(`Invalid kg value: ${s}`)
  const neg = t.startsWith('-')
  const [int, frac = ''] = t.replace('-', '').split('.')
  const grams = BigInt(int) * 1000n + BigInt((frac + '000').slice(0, 3))
  return neg ? -grams : grams
}

export function fromGrams(g: bigint): string {
  const neg = g < 0n
  const abs = neg ? -g : g
  const int = abs / 1000n
  const frac = (abs % 1000n).toString().padStart(3, '0')
  return `${neg ? '-' : ''}${int}.${frac}`
}

export function subKg(a: string | null | undefined, b: string | null | undefined): string {
  return fromGrams(toGrams(a) - toGrams(b))
}

export function signOf(s: string | number | null | undefined): -1 | 0 | 1 {
  if (s === null || s === undefined) return 0
  const v = typeof s === 'number' ? BigInt(s) : toGrams(s)
  return v > 0n ? 1 : v < 0n ? -1 : 0
}

const intFmt = new Intl.NumberFormat('en-US')

/** "1234.500" -> "1,234.500 kg" (always 3 decimals; exact, no float conversion). */
export function formatKg(s: string | null | undefined, unit = true): string {
  if (s === null || s === undefined || s === '') return '—'
  const g = toGrams(s)
  const neg = g < 0n
  const abs = neg ? -g : g
  const int = intFmt.format(abs / 1000n)
  const frac = (abs % 1000n).toString().padStart(3, '0')
  return `${neg ? '−' : ''}${int}.${frac}${unit ? ' kg' : ''}`
}

export function formatCrates(n: number | null | undefined, unit = true): string {
  if (n === null || n === undefined) return '—'
  return `${n < 0 ? '−' : ''}${intFmt.format(Math.abs(n))}${unit ? (Math.abs(n) === 1 ? ' crate' : ' crates') : ''}`
}

export function formatSigned(s: string | number | null | undefined, kind: 'kg' | 'crates'): string {
  if (s === null || s === undefined) return '—'
  const sign = signOf(s) > 0 ? '+' : ''
  return sign + (kind === 'kg' ? formatKg(String(s), false) : formatCrates(Number(s), false))
}

/** Percentage of `part` over `whole` (kg strings or crate numbers), clamped to 0..100 for bars. */
export function percent(part: string | number, whole: string | number | null): number {
  if (whole === null) return 0
  const p = typeof part === 'number' ? BigInt(part) * 1000n : toGrams(part)
  const w = typeof whole === 'number' ? BigInt(whole) * 1000n : toGrams(whole)
  if (w <= 0n) return 0
  return Math.min(100, Number((p * 1000n) / w) / 10)
}
