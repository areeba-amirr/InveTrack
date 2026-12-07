/**
 * USB barcode scanners act as keyboards: they "type" the code very fast and press Enter. This
 * recognises such a burst anywhere on the Scan Product page, so the scanner works without first
 * clicking into the code box. People type far slower than `maxGapMs` between keys, so ordinary
 * typing is never mistaken for a scan (the code box handles typed codes itself).
 */
export function createKeyboardScanBuffer({ maxGapMs = 60, minLength = 6, maxLength = 64, now = () => performance.now() }: { maxGapMs?: number; minLength?: number; maxLength?: number; now?: () => number } = {}) {
  let buffer = ''
  let lastAt = Number.NEGATIVE_INFINITY
  return {
    /** Feed every keydown's `key`. Returns the scanned code when a fast burst ends with Enter. */
    key(key: string): string | null {
      const t = now()
      if (t - lastAt > maxGapMs) buffer = ''
      lastAt = t
      if (key === 'Enter') {
        const code = buffer
        buffer = ''
        return code.length >= minLength && code.length <= maxLength ? code : null
      }
      if (key.length === 1) buffer += key
      else if (key !== 'Shift') buffer = '' // Shift comes with capital letters in Code 128
      return null
    },
  }
}
