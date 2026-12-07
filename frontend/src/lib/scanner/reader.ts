import type { DetectedBarcode, Detector } from './camera'
import type { ZXingReader } from './detector'
import { cropRect, enhance, type Pass, PASSES } from './enhance'
import { findBarcodeLike, type Presence } from './presence'

export interface FrameStats {
  /** Which pass read this frame. */
  pass: string
  /** Time to grab, prepare and decode the frame, and each step. */
  ms: number
  grabMs: number
  prepMs: number
  decodeMs: number
  width: number
  height: number
}

/**
 * Reads barcodes from a live <video>. Each call grabs the current frame and decodes it with the
 * next pass (see enhance.ts), so successive frames get different treatments. Where the browser
 * has its own BarcodeDetector (Chrome on Android / macOS: an ML-based reader that copes well with
 * blur) it is used between the zxing passes.
 */
export function createFrameReader(video: HTMLVideoElement, zxing: ZXingReader, native: Detector | null) {
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  if (!ctx) throw new Error('Canvas 2D is not available')
  const schedule: (Pass | 'native')[] = native ? PASSES.flatMap((p) => ['native' as const, p]) : PASSES
  let step = 0
  let last: FrameStats | null = null
  // Barcode-like pattern seen (for "in view but unreadable" feedback); checked at most twice a second.
  let presence: (Presence & { at: number }) | null = null
  let presenceCheckedAt = Number.NEGATIVE_INFINITY

  return {
    get last() {
      return last
    },
    /** The last barcode-like pattern seen, with the time it was seen (performance.now()). */
    get presence() {
      return presence
    },
    async detect(): Promise<DetectedBarcode[]> {
      const w = video.videoWidth
      const h = video.videoHeight
      if (!w || !h) return []
      const pass = schedule[step++ % schedule.length]
      const t0 = performance.now()
      let t1 = t0
      let t2 = t0
      let found: DetectedBarcode[]
      if (pass === 'native' && native) {
        t1 = t2 = performance.now()
        found = await native.detect(video as never)
      } else if (pass !== 'native') {
        // Only the part of the frame this pass reads is copied out of the video.
        const r = cropRect(w, h, pass)
        if (canvas.width !== r.w || canvas.height !== r.h) {
          canvas.width = r.w
          canvas.height = r.h
        }
        ctx.drawImage(video, r.x, r.y, r.w, r.h, 0, 0, r.w, r.h)
        const img = ctx.getImageData(0, 0, r.w, r.h)
        if (pass.crop === 1 && pass.cropH === 1 && t0 - presenceCheckedAt >= 500) {
          presenceCheckedAt = t0
          const p = findBarcodeLike(img.data, r.w, r.h)
          if (p) presence = { ...p, at: t0 }
        }
        t1 = performance.now()
        const input = pass.avg || pass.sharpen ? enhance(img.data, r.w, r.h, pass) : img
        const data = input instanceof ImageData ? input : new ImageData(input.data, input.width, input.height)
        t2 = performance.now()
        found = await zxing.read(data, pass.minLineCount)
      } else {
        found = []
      }
      const t3 = performance.now()
      const name = pass === 'native' ? 'native' : pass.name
      last = { pass: name, ms: t3 - t0, grabMs: t1 - t0, prepMs: t2 - t1, decodeMs: t3 - t2, width: w, height: h }
      return found.map((b) => ({ rawValue: b.rawValue, format: b.format, pass: name }))
    },
  }
}
