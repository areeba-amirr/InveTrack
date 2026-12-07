/** Helpers for the simplified stock system. */

import { ApiError } from '@/lib/api/client'
import { errorMessage } from '@/lib/forms'

/** Human label for a stock ledger movement type. */
export function movementLabel(type: string): string {
  if (type === 'STOCK_IN') return 'Stock in'
  if (type === 'STOCK_OUT') return 'Stock out'
  return type.charAt(0) + type.slice(1).toLowerCase().replaceAll('_', ' ')
}

const MONEY = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** "Rs. 5,000.00" from a decimal string (prices arrive as strings to keep exact values). */
export function formatMoney(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  return `Rs. ${MONEY.format(Number(value))}`
}

/** Common units offered in the product form (any other short unit may be typed). */
export const UNIT_SUGGESTIONS = ['pcs', 'box', 'pack', 'set', 'pair', 'kg', 'g', 'litre', 'ml', 'metre', 'roll', 'bag', 'carton', 'dozen']

/**
 * Client-side mirror of the server's barcode rule: printable characters without spaces, at
 * most 64; an all-digit code of 8, 12 or 13 digits (EAN-8 / UPC-A / EAN-13) must have a
 * correct GS1 check digit. Returns an error message, or null when valid.
 */
export function barcodeProblem(code: string): string | null {
  if (!code) return null
  if (!/^[!-~]{1,64}$/.test(code)) return 'Letters, digits and symbols only, no spaces (max 64)'
  if (/^\d+$/.test(code) && [8, 12, 13].includes(code.length) && !gs1Valid(code))
    return `The check digit of this ${code.length}-digit barcode is wrong. Check for a typing mistake.`
  return null
}

/** GS1 check digit: from the right, weights 3, 1, 3, ... (excluding the check digit). */
function checkDigitOk(code: string): boolean {
  const digits = [...code].map(Number)
  const check = digits.pop()!
  const total = digits.reverse().reduce((sum, d, i) => sum + d * (i % 2 === 0 ? 3 : 1), 0)
  return (10 - (total % 10)) % 10 === check
}

/** UPC-E (8 digits, number system 0/1) -> the UPC-A it stands for. */
export function expandUpcE(code: string): string | null {
  if (!/^[01]\d{7}$/.test(code)) return null
  const n = code[0], d = code.slice(1, 7), check = code[7], last = d[5]
  let body: string
  if ('012'.includes(last)) body = d.slice(0, 2) + last + '0000' + d.slice(2, 5)
  else if (last === '3') body = d.slice(0, 3) + '00000' + d.slice(3, 5)
  else if (last === '4') body = d.slice(0, 4) + '00000' + d[4]
  else body = d.slice(0, 5) + '0000' + last
  return n + body + check
}

/** Valid EAN-13 / UPC-A / EAN-8 / UPC-E number (same rules as the server). */
export function gs1Valid(code: string): boolean {
  if (code.length === 8) {
    const upca = expandUpcE(code)
    return checkDigitOk(code) || (upca !== null && checkDigitOk(upca))
  }
  return checkDigitOk(code)
}

/** Why a product lookup (scan or typed code) found nothing. */
export interface LookupFailure {
  kind: 'not-found' | 'invalid' | 'error'
  message: string
}

/** Turns a failed GET /stock/lookup into a message for the Scan Product page. */
export function describeLookupError(err: unknown, code: string): LookupFailure {
  if (err instanceof ApiError && err.kind === 'http') {
    if (err.status === 404)
      return { kind: 'not-found', message: `No product has the barcode or product code “${code}”. Check the code, or add the product on the Products & Stock page.` }
    if (err.status === 422) return { kind: 'invalid', message: `“${code}” is not a valid barcode or product code.` }
  }
  return { kind: 'error', message: errorMessage(err) }
}
