/**
 * Is something barcode-like in view, even if it cannot be decoded? Used only for feedback
 * ("a barcode is in view but too small / blurry for this camera") — never to identify a product.
 *
 * A 1D barcode is a patch with strong brightness changes across the bars and almost none along
 * them. The frame is split into tiles; a tile is "bar-like" when its across-bar gradient is
 * strong and at least BAR_RATIO times its along-bar gradient. A horizontal run of such tiles (or
 * a vertical run, for a barcode turned 90°) is reported with its length in pixels — roughly the
 * barcode's width, which tells whether it has enough pixels to be decoded at all.
 */

export interface Presence {
  /** Length of the longest run of bar-like tiles, in frame pixels (≈ barcode width). */
  widthPx: number
  /** Where the run is (frame pixels; for diagnostics and tests). */
  x: number
  y: number
}

const TILE = 16
const STEP = 2 // sample every 2nd pixel inside a tile
const BAR_RATIO = 2.5
const MIN_GRADIENT = 10 // mean absolute difference (0–255) between samples STEP apart
const MIN_RUN = 3 // tiles
const EDGE = 6 // brightness step that counts as an edge
const MIN_ALTERNATIONS = 3 // bars: several dark/light edges per tile (a single edge is not a barcode)

/**
 * Median, over three lines through the tile, of how often the edge direction flips (dark→light,
 * light→dark) across the bars. A barcode tile has many; a door frame or table edge has one.
 */
function alternations(lum: (x: number, y: number) => number, x0: number, y0: number, acrossX: boolean): number {
  const counts: number[] = []
  for (const k of [4, 8, 12]) {
    let flips = 0
    let last = 0
    for (let i = 0; i < TILE - 1; i++) {
      const d = acrossX ? lum(x0 + i + 1, y0 + k) - lum(x0 + i, y0 + k) : lum(x0 + k, y0 + i + 1) - lum(x0 + k, y0 + i)
      if (Math.abs(d) < EDGE) continue
      const sign = d > 0 ? 1 : -1
      if (sign !== last) {
        if (last !== 0) flips++
        last = sign
      }
    }
    counts.push(flips)
  }
  counts.sort((a, b) => a - b)
  return counts[1]
}

/** Scans RGBA pixels (canvas layout). Returns null when nothing barcode-like is present. */
export function findBarcodeLike(rgba: Uint8ClampedArray, w: number, h: number): Presence | null {
  const cols = Math.floor(w / TILE)
  const rows = Math.floor(h / TILE)
  if (cols < MIN_RUN || rows < 1) return null
  const horiz = new Uint8Array(cols * rows) // bars vertical (barcode upright)
  const vert = new Uint8Array(cols * rows) // bars horizontal (barcode turned 90°)
  const lum = (x: number, y: number) => {
    const i = (y * w + x) * 4
    return (rgba[i] * 77 + rgba[i + 1] * 150 + rgba[i + 2] * 29) >> 8
  }
  for (let ty = 0; ty < rows; ty++) {
    for (let tx = 0; tx < cols; tx++) {
      let gx = 0
      let gy = 0
      let n = 0
      const x0 = tx * TILE
      const y0 = ty * TILE
      for (let y = y0; y < y0 + TILE - STEP; y += STEP) {
        for (let x = x0; x < x0 + TILE - STEP; x += STEP) {
          const v = lum(x, y)
          gx += Math.abs(lum(x + STEP, y) - v)
          gy += Math.abs(lum(x, y + STEP) - v)
          n++
        }
      }
      gx /= n
      gy /= n
      const t = ty * cols + tx
      if (gx >= MIN_GRADIENT && gx >= BAR_RATIO * gy && alternations(lum, x0, y0, true) >= MIN_ALTERNATIONS) horiz[t] = 1
      else if (gy >= MIN_GRADIENT && gy >= BAR_RATIO * gx && alternations(lum, x0, y0, false) >= MIN_ALTERNATIONS) vert[t] = 1
    }
  }
  let best = 0
  let at = { x: 0, y: 0 }
  for (let ty = 0; ty < rows; ty++) {
    let run = 0
    for (let tx = 0; tx < cols; tx++) {
      run = horiz[ty * cols + tx] ? run + 1 : 0
      if (run > best) {
        best = run
        at = { x: (tx - run + 1) * TILE, y: ty * TILE }
      }
    }
  }
  for (let tx = 0; tx < cols; tx++) {
    let run = 0
    for (let ty = 0; ty < rows; ty++) {
      run = vert[ty * cols + tx] ? run + 1 : 0
      if (run > best) {
        best = run
        at = { x: tx * TILE, y: (ty - run + 1) * TILE }
      }
    }
  }
  return best >= MIN_RUN ? { widthPx: best * TILE, ...at } : null
}

/**
 * Pixels a 1D barcode needs to be decodable: EAN-13 / UPC-A have 95 modules and decoders need
 * about 2 pixels per module.
 */
export const MIN_READABLE_WIDTH_PX = 190
