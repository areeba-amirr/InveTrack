/**
 * Image passes that make real webcam frames readable.
 *
 * zxing reads sharp barcodes well but fails completely once the bars are slightly out of focus
 * or only ~2 pixels wide — exactly what a laptop webcam produces (most are fixed-focus, sharp
 * only from ~40 cm). Measured on generated webcam-like frames, the unprocessed frame was read in
 * 34 of 55 cases; rotating through these passes (one per video frame) read 42 of 55. The rest
 * are physical limits (fewer than ~2 pixels per bar, or blur wider than a bar).
 *
 * Each pass: take the centre of the frame (where the on-screen frame tells the user to hold the
 * barcode), average along the bars (removes sensor noise without touching bar edges), then
 * sharpen across the bars (an unsharp mask that restores the narrow bars defocus washes out).
 * Different blur amounts need different strengths, hence several passes.
 *
 * Wrong values: a blurred barcode can be decoded as a different number whose check digit happens
 * to be valid. Sharpening makes this more likely (its ringing adds false edges), and it happened
 * even on the unprocessed frame. zxing returns a 1D result once `minLineCount` scan lines agree
 * (default 2, which the barcode-detector wrapper could not change). Raising it removes wrong
 * reads at a small cost in correct ones: unprocessed and light sharpening use 4 lines, the
 * smoothing + sharpening passes 12. (8 was tried first: a real-browser test still produced a
 * wrong EAN-13 from a defocused frame, read on two frames; 12 removed it.)
 * Enhanced reads are still only used once repeated on a second frame (see `createConfirmer`).
 */

export interface Gray {
  /** Luminance 0–255 (may overshoot after sharpening; clamped when converted back). */
  g: Float32Array
  w: number
  h: number
}

export interface Pass {
  name: string
  /** Part of the frame used: width and height as fractions, centred. 1 = whole frame. */
  crop: number
  cropH: number
  /** Half-height of the vertical average (0 = none). */
  avg: number
  /** Radius and strength of the horizontal sharpening (0 = none). */
  sharpen: number
  amount: number
  /** Scan lines that must decode identically before zxing reports a barcode (see above). */
  minLineCount: number
}

/** Passes tried in turn, one per video frame. The first reads the whole, unprocessed frame. */
export const PASSES: Pass[] = [
  { name: 'full frame', crop: 1, cropH: 1, avg: 0, sharpen: 0, amount: 0, minLineCount: 4 },
  { name: 'sharpen 3', crop: 0.8, cropH: 0.5, avg: 0, sharpen: 3, amount: 1.5, minLineCount: 4 },
  { name: 'smooth + sharpen 2', crop: 0.8, cropH: 0.5, avg: 4, sharpen: 2, amount: 2, minLineCount: 12 },
  { name: 'smooth + sharpen 4', crop: 0.8, cropH: 0.5, avg: 4, sharpen: 4, amount: 2.5, minLineCount: 12 },
  { name: 'smooth + sharpen 6', crop: 0.8, cropH: 0.5, avg: 5, sharpen: 6, amount: 1.5, minLineCount: 12 },
]

/** The centred region a pass reads, in pixels of a w×h frame. */
export function cropRect(w: number, h: number, pass: Pick<Pass, 'crop' | 'cropH'>) {
  const cw = Math.max(1, Math.round(w * pass.crop))
  const ch = Math.max(1, Math.round(h * pass.cropH))
  return { x: Math.floor((w - cw) / 2), y: Math.floor((h - ch) / 2), w: cw, h: ch }
}

/** RGBA pixels (canvas ImageData layout) to luminance. */
export function toGray(rgba: Uint8ClampedArray, w: number, h: number): Gray {
  const g = new Float32Array(w * h)
  for (let i = 0, j = 0; i < g.length; i++, j += 4) g[i] = 0.299 * rgba[j] + 0.587 * rgba[j + 1] + 0.114 * rgba[j + 2]
  return { g, w, h }
}

/** Running average over 2r+1 rows (along vertical bars). */
export function averageAlongBars({ g, w, h }: Gray, r: number): Gray {
  if (r < 1) return { g, w, h }
  const out = new Float32Array(g.length)
  for (let x = 0; x < w; x++) {
    let sum = 0
    let n = 0
    for (let y = 0; y <= r && y < h; y++) {
      sum += g[y * w + x]
      n++
    }
    for (let y = 0; y < h; y++) {
      out[y * w + x] = sum / n
      const add = y + r + 1
      const sub = y - r
      if (add < h) {
        sum += g[add * w + x]
        n++
      }
      if (sub >= 0) {
        sum -= g[sub * w + x]
        n--
      }
    }
  }
  return { g: out, w, h }
}

/** Unsharp mask along each row: v + amount * (v - mean of the 2r+1 neighbours). */
export function sharpenAcrossBars({ g, w, h }: Gray, r: number, amount: number): Gray {
  if (r < 1 || amount <= 0) return { g, w, h }
  const out = new Float32Array(g.length)
  for (let y = 0; y < h; y++) {
    const row = y * w
    let sum = 0
    let n = 0
    for (let x = 0; x <= r && x < w; x++) {
      sum += g[row + x]
      n++
    }
    for (let x = 0; x < w; x++) {
      const v = g[row + x]
      out[row + x] = v + amount * (v - sum / n)
      const add = x + r + 1
      const sub = x - r
      if (add < w) {
        sum += g[row + add]
        n++
      }
      if (sub >= 0) {
        sum -= g[row + sub]
        n--
      }
    }
  }
  return { g: out, w, h }
}

/** Luminance back to RGBA (grey), clamped to 0–255. */
export function toRGBA({ g, w, h }: Gray): { data: Uint8ClampedArray<ArrayBuffer>; width: number; height: number } {
  const data = new Uint8ClampedArray(w * h * 4)
  for (let i = 0, j = 0; i < g.length; i++, j += 4) {
    const v = g[i] < 0 ? 0 : g[i] > 255 ? 255 : g[i]
    data[j] = data[j + 1] = data[j + 2] = v
    data[j + 3] = 255
  }
  return { data, width: w, height: h }
}

/**
 * Applies a pass to an RGBA crop that was already cut to `cropRect(...)`: the same result as
 * toGray → averageAlongBars → sharpenAcrossBars → toRGBA, but in one sequential sweep (fast
 * enough for every video frame). `rowStep` > 1 keeps only every n-th row; it is not used:
 * tests showed that dropping rows loses reads of defocused barcodes.
 */
export function enhance(rgba: Uint8ClampedArray, w: number, h: number, pass: Pass, rowStep = 1) {
  const r = Math.max(0, pass.avg)
  const outH = Math.ceil(h / rowStep)
  const data = new Uint8ClampedArray(w * outH * 4)
  // Luminance once per pixel (each row enters and leaves the running sums).
  const gray = new Float32Array(w * h)
  for (let i = 0, j = 0; i < gray.length; i++, j += 4) gray[i] = 0.299 * rgba[j] + 0.587 * rgba[j + 1] + 0.114 * rgba[j + 2]
  const lum = (y: number, x: number) => gray[y * w + x]
  // Running sums of each column over rows [y - r, y + r].
  const colSum = new Float32Array(w)
  let n = 0
  for (let y = 0; y <= r && y < h; y++) {
    for (let x = 0; x < w; x++) colSum[x] += lum(y, x)
    n++
  }
  const row = new Float32Array(w)
  const sr = pass.sharpen
  const k = pass.amount
  for (let y = 0, oy = 0; y < h; y++) {
    if (y % rowStep === 0) {
      for (let x = 0; x < w; x++) row[x] = colSum[x] / n
      // Unsharp mask across the bars, with a running sum over [x - sr, x + sr].
      let sum = 0
      let m = 0
      for (let x = 0; x <= sr && x < w; x++) {
        sum += row[x]
        m++
      }
      const base = oy * w * 4
      for (let x = 0; x < w; x++) {
        const v = sr > 0 && k > 0 ? row[x] + k * (row[x] - sum / m) : row[x]
        const c = v < 0 ? 0 : v > 255 ? 255 : v
        const j = base + x * 4
        data[j] = data[j + 1] = data[j + 2] = c
        data[j + 3] = 255
        if (sr > 0) {
          const add = x + sr + 1
          const sub = x - sr
          if (add < w) {
            sum += row[add]
            m++
          }
          if (sub >= 0) {
            sum -= row[sub]
            m--
          }
        }
      }
      oy++
    }
    const add = y + r + 1
    const sub = y - r
    if (add < h) {
      for (let x = 0; x < w; x++) colSum[x] += lum(add, x)
      n++
    }
    if (sub >= 0) {
      for (let x = 0; x < w; x++) colSum[x] -= lum(sub, x)
      n--
    }
  }
  return { data, width: w, height: outH }
}
