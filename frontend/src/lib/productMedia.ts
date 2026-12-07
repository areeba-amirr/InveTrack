/**
 * Product photos and product barcode lists: the parts that need no browser (validation,
 * duplicate detection), kept separate so they can be unit-tested.
 */

import { expandUpcE } from '@/lib/stock'

/** Photo types the server accepts (it re-encodes every photo to JPEG). */
export const IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp'] as const
export const IMAGE_ACCEPT = '.jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp'
/** Largest photo file accepted (the server allows the same). */
export const MAX_IMAGE_BYTES = 5 * 1024 * 1024

/** Why a chosen file cannot be used as a product photo, or null when it can. */
export function imageFileProblem(file: { type: string; size: number; name?: string }): string | null {
  const type = file.type.toLowerCase()
  const ext = (file.name ?? '').toLowerCase().match(/\.([a-z0-9]+)$/)?.[1]
  const okType = (IMAGE_TYPES as readonly string[]).includes(type) || type === 'image/jpg' || (!type && ['jpg', 'jpeg', 'png', 'webp'].includes(ext ?? ''))
  if (!okType) return 'Choose a JPG, PNG or WebP image.'
  if (file.size === 0) return 'This file is empty.'
  if (file.size > MAX_IMAGE_BYTES) return `This image is ${(file.size / 1048576).toFixed(1)} MB. The limit is 5 MB.`
  return null
}

/**
 * One GS1 number can be written several ways: UPC-A (12 digits), the same as EAN-13 with a
 * leading 0, and UPC-E (8 digits). Camera readers report a UPC-A as the 13-digit EAN form. This
 * gives the one form all of them share (the 12-digit UPC-A), so the same barcode is recognised
 * whichever way it was scanned or typed; other codes are compared exactly (as the server does).
 */
export function barcodeKey(code: string): string {
  if (!/^\d+$/.test(code)) return code
  if (code.length === 13 && code.startsWith('0')) return code.slice(1)
  if (code.length === 8) return expandUpcE(code) ?? code
  return code
}

export function sameBarcode(a: string, b: string): boolean {
  return a === b || barcodeKey(a) === barcodeKey(b)
}

/** The barcode in `list` that is the same as `code` (in any equivalent form), if any. */
export function findSameBarcode(list: readonly string[], code: string): string | undefined {
  return list.find((c) => sameBarcode(c, code))
}

/** Most barcodes one product may have (the server's limit). */
export const MAX_BARCODES = 50
