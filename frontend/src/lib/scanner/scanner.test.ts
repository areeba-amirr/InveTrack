/**
 * Phase 4 scanning logic. Runs in Node: no browser, no real camera. The decode tests feed
 * generated barcode images to the same zxing-cpp WebAssembly reader, with the same options, the
 * page uses.
 */
import fullWasmUrl from 'zxing-wasm/full/zxing_full.wasm?inline'
import readerWasmUrl from 'zxing-wasm/reader/zxing_reader.wasm?inline'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/client'
import { barcodeProblem, describeLookupError, expandUpcE, gs1Valid } from '@/lib/stock'

import {
  CAMERA_HELP,
  type CameraProblem,
  cameraProblem,
  cameraSupport,
  cleanCode,
  createConfirmer,
  createScanGate,
  type DetectedBarcode,
  runScanLoop,
  stopStream,
  videoConstraints,
} from './camera'
import { createZXingReader, type ZXingReader } from './detector'
import { playSuccessTone, unlockAudio } from './feedback'
import { createKeyboardScanBuffer } from './keyboard'
import { findBarcodeLike, MIN_READABLE_WIDTH_PX } from './presence'
import { averageAlongBars, cropRect, enhance, PASSES, sharpenAcrossBars, toGray, toRGBA } from './enhance'

describe('camera availability', () => {
  it('needs a secure page (https or localhost)', () => {
    expect(cameraSupport({ secure: false, mediaDevices: { getUserMedia: () => null } })).toBe('insecure')
  })
  it('needs getUserMedia', () => {
    expect(cameraSupport({ secure: true, mediaDevices: undefined })).toBe('unsupported')
    expect(cameraSupport({ secure: true, mediaDevices: {} })).toBe('unsupported')
  })
  it('is available otherwise', () => {
    expect(cameraSupport({ secure: true, mediaDevices: { getUserMedia: () => null } })).toBeNull()
  })
})

describe('camera errors', () => {
  const err = (name: string) => Object.assign(new Error(name), { name })
  it.each([
    ['NotAllowedError', 'denied'],
    ['SecurityError', 'denied'],
    ['NotFoundError', 'no-camera'],
    ['OverconstrainedError', 'no-camera'],
    ['NotReadableError', 'busy'],
    ['AbortError', 'busy'],
    ['TypeError', 'failed'],
  ])('%s -> %s', (name, problem) => {
    expect(cameraProblem(err(name))).toBe(problem)
  })
  it('handles non-errors', () => {
    expect(cameraProblem('nope')).toBe('failed')
    expect(cameraProblem(null)).toBe('failed')
  })
  it('every problem has instructions that point to typing the code', () => {
    const problems: CameraProblem[] = ['insecure', 'unsupported', 'denied', 'no-camera', 'busy', 'reader', 'failed']
    for (const p of problems) {
      expect(CAMERA_HELP[p].title).toBeTruthy()
      expect(CAMERA_HELP[p].text).toMatch(/type the code/i)
    }
    expect(CAMERA_HELP.insecure.text).toMatch(/https:\/\/.*localhost/)
  })
})

describe('codes', () => {
  it('removes spaces and control characters', () => {
    expect(cleanCode('  4006381333931\n')).toBe('4006381333931')
    expect(cleanCode('\u001dABC-1\u0000')).toBe('ABC-1')
    expect(cleanCode('   ')).toBe('')
  })
})

describe('duplicate scan protection', () => {
  it('accepts one code at a time until released', () => {
    const g = createScanGate({ now: () => 0 })
    expect(g.tryAccept('A')).toBe(true)
    expect(g.tryAccept('A')).toBe(false)
    expect(g.tryAccept('B')).toBe(false) // busy with A
    g.release()
    expect(g.tryAccept('B')).toBe(true)
  })
  it('ignores the same code again during the cooldown', () => {
    let t = 0
    const g = createScanGate({ cooldownMs: 3000, now: () => t })
    expect(g.tryAccept('A')).toBe(true)
    g.release()
    t = 2999
    expect(g.tryAccept('A')).toBe(false)
    t = 3000
    expect(g.tryAccept('A')).toBe(true)
  })
  it('scan another product forgets the last code', () => {
    const g = createScanGate({ now: () => 0 })
    g.tryAccept('A')
    g.reset()
    expect(g.tryAccept('A')).toBe(true)
  })
  it('ignores empty codes', () => {
    expect(createScanGate().tryAccept('')).toBe(false)
  })
  it('a blocked (unknown) code is never accepted again until reset', () => {
    let t = 0
    const g = createScanGate({ cooldownMs: 1000, now: () => t })
    g.block('X')
    t = 10_000
    expect(g.tryAccept('X')).toBe(false)
    expect(g.tryAccept('Y')).toBe(true)
    g.reset()
    expect(g.tryAccept('X')).toBe(true)
  })
})

/** A detector that returns one prepared result per frame. */
function fakeDetector(frames: (DetectedBarcode[] | Error)[]) {
  let i = 0
  return {
    calls: () => i,
    detect: vi.fn(async () => {
      const f = frames[Math.min(i++, frames.length - 1)]
      if (f instanceof Error) throw f
      return f
    }),
  }
}

describe('detection loop', () => {
  const ean = { rawValue: '4006381333931', format: 'ean_13' }

  it('submits a barcode held in front of the camera only once', async () => {
    const detector = fakeDetector([[], [ean], [ean], [ean], [ean], [ean]])
    const abort = new AbortController()
    const onCode = vi.fn()
    let ticks = 0
    await runScanLoop({
      detector, source: null, gate: createScanGate(), onCode, signal: abort.signal,
      wait: async () => { if (++ticks >= 6) abort.abort() },
    })
    expect(onCode).toHaveBeenCalledTimes(1)
    expect(onCode).toHaveBeenCalledWith('4006381333931', 'ean_13')
    expect(detector.detect).toHaveBeenCalledTimes(2) // no decoding while the lookup is pending
  })

  it('reports a frame that fails to decode (never silently) and keeps scanning', async () => {
    const failure = new Error('decoder exploded')
    const detector = fakeDetector([failure, [], [ean]])
    const abort = new AbortController()
    const onCode = vi.fn(() => abort.abort())
    const onError = vi.fn()
    const onFrame = vi.fn()
    await runScanLoop({ detector, source: null, gate: createScanGate(), onCode, onError, onFrame, signal: abort.signal, wait: async () => {} })
    expect(onError).toHaveBeenCalledExactlyOnceWith(failure)
    expect(onFrame).toHaveBeenCalledTimes(2) // the empty frame and the one with the barcode
    expect(onCode).toHaveBeenCalledTimes(1)
  })

  it('keeps scanning after an unknown barcode, without looking it up again', async () => {
    const other = { rawValue: '96385074', format: 'ean_8' }
    const detector = fakeDetector([[ean], [ean], [ean], [other]])
    const gate = createScanGate({ now: () => 0 })
    const abort = new AbortController()
    const codes: string[] = []
    await runScanLoop({
      detector, source: null, gate, signal: abort.signal, wait: async () => {},
      onCode: (code) => {
        codes.push(code)
        if (code === ean.rawValue) { gate.block(code); gate.release() } // "Product not found"
        else abort.abort()
      },
    })
    expect(codes).toEqual(['4006381333931', '96385074'])
  })

  it('does not decode before the video is ready', async () => {
    const detector = fakeDetector([[ean]])
    const abort = new AbortController()
    let ticks = 0
    await runScanLoop({
      detector, source: null, gate: createScanGate(), onCode: vi.fn(), signal: abort.signal,
      isReady: () => false, wait: async () => { if (++ticks >= 3) abort.abort() },
    })
    expect(detector.detect).not.toHaveBeenCalled()
  })

  it('takes the first usable code when several are visible', async () => {
    const detector = fakeDetector([[{ rawValue: '  ', format: 'code_128' }, ean, { rawValue: '96385074', format: 'ean_8' }]])
    const abort = new AbortController()
    const onCode = vi.fn(() => abort.abort())
    await runScanLoop({ detector, source: null, gate: createScanGate(), onCode, signal: abort.signal, wait: async () => {} })
    expect(onCode).toHaveBeenCalledWith('4006381333931', 'ean_13')
  })

  it('stops immediately when the page closes the camera', async () => {
    const abort = new AbortController()
    abort.abort()
    const detector = fakeDetector([[ean]])
    await runScanLoop({ detector, source: null, gate: createScanGate(), onCode: vi.fn(), signal: abort.signal })
    expect(detector.detect).not.toHaveBeenCalled()
  })

  it('ignores a result that arrives after the camera was closed', async () => {
    const abort = new AbortController()
    const detector = { detect: vi.fn(async () => { abort.abort(); return [ean] }) }
    const onCode = vi.fn()
    await runScanLoop({ detector, source: null, gate: createScanGate(), onCode, signal: abort.signal, wait: async () => {} })
    expect(onCode).not.toHaveBeenCalled()
  })
})

describe('read confirmation (no wrong product from a sharpening artefact)', () => {
  it('uses reads of the unprocessed frame, the native detector or plain detectors at once', () => {
    const c = createConfirmer({ now: () => 0 })
    expect(c.confirm('A', 'full frame')).toBe(true)
    expect(c.confirm('B', 'native')).toBe(true)
    expect(c.confirm('C', undefined)).toBe(true)
  })
  it('needs an enhanced read to be repeated on a second frame', () => {
    const c = createConfirmer({ now: () => 0 })
    expect(c.confirm('A', 'sharpen 3')).toBe(false)
    expect(c.confirm('A', 'smooth + sharpen 2')).toBe(true)
  })
  it('accepts a barcode only one pass can decode, on its third read', () => {
    const c = createConfirmer({ now: () => 0 })
    expect(c.confirm('0036000291452', 'smooth + sharpen 4')).toBe(false)
    expect(c.confirm('0036000291452', 'smooth + sharpen 4')).toBe(false) // one pass twice: not yet
    expect(c.confirm('0036000291452', 'smooth + sharpen 4')).toBe(true)
  })
  it('a tie with another value is not enough', () => {
    const c = createConfirmer({ now: () => 0 })
    c.confirm('A', 'sharpen 3')
    c.confirm('B', 'smooth + sharpen 2')
    c.confirm('B', 'smooth + sharpen 4')
    expect(c.confirm('A', 'smooth + sharpen 6')).toBe(false) // 2 reads vs 2
  })
  it('rejects an enhanced value contradicted by the unprocessed frame (seen in a real-browser test)', () => {
    const c = createConfirmer({ now: () => 0 })
    expect(c.confirm('5012345678900', 'full frame')).toBe(true) // true code (blocked: unknown product)
    expect(c.confirm('0011347612900', 'smooth + sharpen 6')).toBe(false)
    expect(c.confirm('0011347612900', 'smooth + sharpen 4')).toBe(false) // read twice, still rejected
  })
  it('rejects an enhanced value that is not the most frequent read', () => {
    const c = createConfirmer({ now: () => 0 })
    for (const p of ['sharpen 3', 'smooth + sharpen 2', 'smooth + sharpen 4']) c.confirm('TRUE', p)
    c.confirm('WRONG', 'sharpen 3')
    expect(c.confirm('WRONG', 'smooth + sharpen 6')).toBe(false) // 2 reads vs 3
    expect(c.confirm('TRUE', 'smooth + sharpen 6')).toBe(true)
  })
  it('ignores a different enhanced value while the accepted barcode is still in view (seen in a real-browser test)', () => {
    let t = 0
    const c = createConfirmer({ now: () => t })
    expect(c.confirm('5012345678900', 'smooth + sharpen 4')).toBe(false)
    t = 100
    expect(c.confirm('5012345678900', 'smooth + sharpen 6')).toBe(true) // accepted (unknown product)
    t = 2500 // its reads have left the 2 s window, but it was accepted 2.4 s ago
    expect(c.confirm('7011445678900', 'smooth + sharpen 4')).toBe(false)
    t = 2600
    expect(c.confirm('7011445678900', 'smooth + sharpen 4')).toBe(false)
    expect(c.confirm('7011445678900', 'full frame')).toBe(true) // the plain frame is trusted
  })
  it('replays the real-browser log: one pass reads a wrong value twice, 3.1 s after the true code', () => {
    let t = 7645
    const c = createConfirmer({ now: () => t })
    for (const [at, pass] of [[7645, 'full frame'], [7902, 'smooth + sharpen 2'], [8010, 'smooth + sharpen 4'], [8540, 'smooth + sharpen 2']] as const) {
      t = at
      c.confirm('5012345678900', pass)
    }
    t = 11191
    expect(c.confirm('7011445678900', 'smooth + sharpen 4')).toBe(false)
    t = 11693
    expect(c.confirm('7011445678900', 'smooth + sharpen 4')).toBe(false)
  })
  it('a new product is accepted once the previous one has left the frame', () => {
    let t = 0
    const c = createConfirmer({ now: () => t })
    c.confirm('A', 'full frame')
    t = 3500
    expect(c.confirm('B', 'smooth + sharpen 2')).toBe(false)
    t = 3600
    expect(c.confirm('B', 'smooth + sharpen 4')).toBe(true)
  })
  it('forgets reads older than the window', () => {
    let t = 0
    const c = createConfirmer({ windowMs: 2000, now: () => t })
    c.confirm('A', 'sharpen 3')
    t = 2500
    expect(c.confirm('A', 'smooth + sharpen 2')).toBe(false)
  })
  it('the loop does not submit an unconfirmed enhanced read', async () => {
    const detector = fakeDetector([[{ rawValue: '7006401333931', format: 'ean_13', pass: 'smooth + sharpen 6' }], [], [], []])
    const abort = new AbortController()
    const onCode = vi.fn()
    let ticks = 0
    await runScanLoop({ detector, source: null, gate: createScanGate(), onCode, signal: abort.signal, wait: async () => { if (++ticks >= 4) abort.abort() } })
    expect(onCode).not.toHaveBeenCalled()
  })
})

describe('camera stream', () => {
  it('stops every track (camera light off)', () => {
    const tracks = [{ stop: vi.fn() }, { stop: vi.fn() }]
    stopStream({ getTracks: () => tracks })
    tracks.forEach((t) => expect(t.stop).toHaveBeenCalledTimes(1))
    expect(() => stopStream(null)).not.toThrow()
  })
  it('prefers the rear camera unless one was chosen', () => {
    expect(videoConstraints()).toMatchObject({ facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } })
    expect(videoConstraints('cam-2')).toMatchObject({ deviceId: { exact: 'cam-2' } })
  })
})

describe('lookup errors', () => {
  it('unknown code', () => {
    const r = describeLookupError(new ApiError('http', 404, 'No product has the barcode or product code X.', null, 'code'), '123')
    expect(r.kind).toBe('not-found')
    expect(r.message).toContain('“123”')
  })
  it('invalid code', () => {
    expect(describeLookupError(new ApiError('http', 422, 'bad', null, 'code'), 'x').kind).toBe('invalid')
  })
  it('server or network problem', () => {
    expect(describeLookupError(new ApiError('network', 0, null), 'x').kind).toBe('error')
    expect(describeLookupError(new Error('boom'), 'x').kind).toBe('error')
  })
})

describe('zxing reader options', () => {
  it('passes the minLineCount of the pass and only the product formats, and maps format names', async () => {
    const calls: unknown[] = []
    const readBarcodes = vi.fn(async (_img: unknown, opts: unknown) => {
      calls.push(opts)
      return [
        { isValid: true, text: '4006381333931', format: 'EAN13' },
        { isValid: false, text: '123', format: 'EAN8' },
      ]
    })
    const reader = createZXingReader(readBarcodes as never)
    expect(await reader.read({} as ImageData, 8)).toEqual([{ rawValue: '4006381333931', format: 'ean_13' }])
    expect(calls[0]).toMatchObject({ minLineCount: 8, formats: ['EAN13', 'EAN8', 'UPCA', 'UPCE', 'Code128'], tryHarder: true })
  })
  it('every pass asks for at least 4 agreeing scan lines; smoothing + sharpening passes for 12', () => {
    for (const p of PASSES) expect(p.minLineCount).toBeGreaterThanOrEqual(p.sharpen >= 2 && p.avg ? 12 : 4)
  })
})

// ------------------------------------------------------------------ real decoding (zxing-cpp)

describe('barcode reader decodes generated barcode images', () => {
  // The .wasm files are inlined by Vite as data: URLs, so no Node APIs are needed.
  const wasm = async (dataUrl: string) => (await fetch(dataUrl)).arrayBuffer()
  type Writer = typeof import('zxing-wasm/full')
  let writer: Writer
  let reader: ZXingReader

  beforeAll(async () => {
    // Browser class the reader uses for result boxes; not present in Node.
    ;(globalThis as Record<string, unknown>).DOMRectReadOnly ??= class {
      x: number
      y: number
      width: number
      height: number
      constructor(x = 0, y = 0, width = 0, height = 0) {
        this.x = x
        this.y = y
        this.width = width
        this.height = height
      }
    }
    writer = await import('zxing-wasm/full')
    await writer.prepareZXingModule({ overrides: { wasmBinary: await wasm(fullWasmUrl) }, fireImmediately: true })
    const { prepareZXingModule, readBarcodes } = await import('zxing-wasm/reader')
    await prepareZXingModule({ overrides: { wasmBinary: await wasm(readerWasmUrl) }, fireImmediately: true })
    reader = createZXingReader(readBarcodes)
  })

  async function image(text: string, format: string): Promise<Blob> {
    const w = await writer.writeBarcode(text, { format: format as never, scale: 3 })
    if (!w.image) throw new Error(w.error)
    return w.image
  }

  // The reader reports UPC-A as EAN-13 with a leading 0 (the same GS1 number) and UPC-E in its
  // expanded 13-digit form. The server's lookup matches all equivalent forms (backend tests).
  it.each([
    ['4006381333931', 'EAN13', '4006381333931', 'ean_13'],
    ['96385074', 'EAN8', '96385074', 'ean_8'],
    ['036000291452', 'UPCA', '0036000291452', 'ean_13'],
    ['01234565', 'UPCE', '0012345000065', 'upc_e'],
    ['INV-P4-001', 'Code128', 'INV-P4-001', 'code_128'],
  ])('%s as %s', async (text, writeFormat, value, format) => {
    const found = await reader.read(await image(text, writeFormat), PASSES[0].minLineCount)
    expect(found.map((b) => [b.rawValue, b.format])).toEqual([[value, format]])
  })

  it('does not read formats outside the product list (QR code)', async () => {
    expect(await reader.read(await image('4006381333931', 'QRCode'), PASSES[0].minLineCount)).toEqual([])
  })
})

describe('product barcode validation (same rules as the server)', () => {
  it.each([
    ['04252614', true], // UPC-E: its check digit comes from the UPC-A form
    ['04252615', false],
    ['96385074', true], // EAN-8
    ['12345678', false],
    ['036000291452', true],
    ['4006381333931', true],
    ['4006381333932', false],
  ])('%s valid: %s', (code, valid) => {
    expect(gs1Valid(code)).toBe(valid)
    expect(barcodeProblem(code) === null).toBe(valid)
  })
  it('expands UPC-E', () => {
    expect(expandUpcE('01234565')).toBe('012345000065')
    expect(expandUpcE('04252614')).toBe('042100005264')
    expect(expandUpcE('96385074')).toBeNull() // starts with 9: not UPC-E
  })
})

// ------------------------------------------------------------------ webcam-like frames

describe('live-frame passes read webcam-like barcodes the plain reader misses', () => {
  type Writer = typeof import('zxing-wasm/full')
  let writer: Writer
  let reader: ZXingReader
  const W = 1280
  const H = 720

  beforeAll(async () => {
    // Browser classes the reader uses; not present in Node.
    ;(globalThis as Record<string, unknown>).DOMRectReadOnly ??= class {
      x = 0
      y = 0
      width = 0
      height = 0
    }
    ;(globalThis as Record<string, unknown>).ImageData ??= class {
      data: Uint8ClampedArray
      width: number
      height: number
      colorSpace = 'srgb'
      constructor(data: Uint8ClampedArray, width: number, height: number) {
        this.data = data
        this.width = width
        this.height = height
      }
    }
    const wasm = async (dataUrl: string) => (await fetch(dataUrl)).arrayBuffer()
    writer = await import('zxing-wasm/full')
    await writer.prepareZXingModule({ overrides: { wasmBinary: await wasm(fullWasmUrl) }, fireImmediately: true })
    const { prepareZXingModule, readBarcodes } = await import('zxing-wasm/reader')
    await prepareZXingModule({ overrides: { wasmBinary: await wasm(readerWasmUrl) }, fireImmediately: true })
    reader = createZXingReader(readBarcodes)
  })

  /** A 1280×720 RGBA camera frame: the barcode on a label, defocused, low contrast, noisy. */
  async function webcamFrame(text: string, format: string, { width = 0.35, blur = 2, contrast = 0.8, noise = 4, seed = 7 }) {
    const { symbol } = await writer.writeBarcode(text, { format: format as never, scale: 1 })
    const quiet = 10
    const modules = symbol.width + 2 * quiet
    const scale = (width * W) / modules
    const barH = width * W * 0.45
    const lo = 128 - 127 * contrast
    const hi = 128 + 100 * contrast
    let g = new Float32Array(W * H)
    for (let y = 0; y < H; y++)
      for (let x = 0; x < W; x++) {
        let v = 95 + 40 * (x / W) + 20 * (y / H)
        const lx = (x - W / 2) / scale + modules / 2
        const ly = y - H / 2 + barH / 2
        if (lx >= -quiet && lx < modules + quiet && ly >= -40 && ly < barH + 40) {
          v = hi
          const mx = Math.floor(lx) - quiet
          if (ly >= 0 && ly < barH && mx >= 0 && mx < symbol.width && symbol.data[Math.min(symbol.height - 1, Math.floor((ly / barH) * symbol.height)) * symbol.width + mx] < 128) v = lo
        }
        g[y * W + x] = v
      }
    const box = (src: Float32Array, horizontal: boolean) => {
      const out = new Float32Array(src.length)
      for (let i = 0; i < src.length; i++) {
        const x = i % W
        const y = (i / W) | 0
        let sum = 0
        for (let k = -blur; k <= blur; k++) {
          const xx = horizontal ? Math.min(W - 1, Math.max(0, x + k)) : x
          const yy = horizontal ? y : Math.min(H - 1, Math.max(0, y + k))
          sum += src[yy * W + xx]
        }
        out[i] = sum / (2 * blur + 1)
      }
      return out
    }
    for (let i = 0; i < 2 && blur > 0; i++) g = box(box(g, true), false)
    let s = seed
    const rand = () => ((s = (s * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff)
    const data = new Uint8ClampedArray(W * H * 4)
    for (let i = 0; i < W * H; i++) {
      const n = Math.sqrt(-2 * Math.log(rand() + 1e-9)) * Math.cos(2 * Math.PI * rand()) * noise
      data[4 * i] = data[4 * i + 1] = data[4 * i + 2] = g[i] + n
      data[4 * i + 3] = 255
    }
    return data
  }

  /** What the page's frame reader does for one pass: cut the crop, enhance it, decode it. */
  async function readWithPass(frame: Uint8ClampedArray, passIndex: number) {
    const pass = PASSES[passIndex]
    const r = cropRect(W, H, pass)
    const crop = new Uint8ClampedArray(r.w * r.h * 4)
    for (let y = 0; y < r.h; y++) crop.set(frame.subarray(((r.y + y) * W + r.x) * 4, ((r.y + y) * W + r.x + r.w) * 4), y * r.w * 4)
    const input = pass.avg || pass.sharpen ? enhance(crop, r.w, r.h, pass) : { data: crop, width: r.w, height: r.h }
    // reader.ts wraps the pixels in `new ImageData` the same way.
    const image = new (globalThis as unknown as { ImageData: new (d: Uint8ClampedArray, w: number, h: number) => ImageData }).ImageData(input.data, input.width, input.height)
    return (await reader.read(image, pass.minLineCount)).map((b) => b.rawValue)
  }

  it.each([
    ['4006381333931', 'EAN13', { width: 0.22, blur: 1 }, '4006381333931', 'small EAN-13 (2.5 px per bar)'],
    ['4006381333931', 'EAN13', { width: 0.55, blur: 3 }, '4006381333931', 'large, defocused EAN-13'],
    ['036000291452', 'UPCA', { width: 0.35, blur: 2 }, '0036000291452', 'defocused UPC-A'],
  ])('%s (%s): %s', async (text, format, opts, expected, _label) => {
    // A few seconds of video: each frame has different sensor noise, as from a real camera.
    const frames = await Promise.all([1, 2, 3, 4].map((seed) => webcamFrame(text, format, { ...opts, seed })))
    // Before the fix only the unprocessed frame was decoded: nothing is read.
    for (const f of frames) expect(await readWithPass(f, 0)).toEqual([])
    // Now: the live loop rotates the passes frame by frame and confirms reads.
    const confirmer = createConfirmer({ now: () => 0 })
    let accepted: string | null = null
    for (let i = 0; i < 3 * PASSES.length && !accepted; i++) {
      for (const code of await readWithPass(frames[i % frames.length], i % PASSES.length)) {
        if (confirmer.confirm(code, PASSES[i % PASSES.length].name)) {
          accepted = code
          break
        }
      }
    }
    expect(accepted).toBe(expected)
  }, 120_000)

  it('a slightly defocused Code 128 is read and accepted', async () => {
    const frame = await webcamFrame('INV-P4-001', 'Code128', { width: 0.55, blur: 2 })
    const confirmer = createConfirmer({ now: () => 0 })
    const read = await readWithPass(frame, 0)
    expect(read).toEqual(['INV-P4-001'])
    expect(confirmer.confirm(read[0], PASSES[0].name)).toBe(true)
  })

  it('a sharp barcode is read by the first, unprocessed pass', async () => {
    const frame = await webcamFrame('96385074', 'EAN8', { width: 0.35, blur: 0, noise: 2 })
    expect(await readWithPass(frame, 0)).toEqual(['96385074'])
  })
})

describe('enhance() fast path', () => {
  it('matches the step-by-step filters (every row kept)', () => {
    const w = 40
    const h = 12
    const rgba = new Uint8ClampedArray(w * h * 4)
    for (let i = 0; i < w * h; i++) {
      const v = ((i % w) * 37 + Math.floor(i / w) * 11) % 256
      rgba[4 * i] = v
      rgba[4 * i + 1] = (v * 3) % 256
      rgba[4 * i + 2] = 255 - v
      rgba[4 * i + 3] = 255
    }
    for (const pass of PASSES) {
      const slow = toRGBA(sharpenAcrossBars(averageAlongBars(toGray(rgba, w, h), pass.avg), pass.sharpen, pass.amount))
      const fast = enhance(rgba, w, h, pass, 1)
      expect(fast.height).toBe(h)
      let maxDiff = 0
      for (let i = 0; i < fast.data.length; i++) maxDiff = Math.max(maxDiff, Math.abs(fast.data[i] - slow.data[i]))
      expect(maxDiff).toBeLessThanOrEqual(1) // float rounding only
    }
  })
  it('keeps every row by default (rowStep 2 keeps every second row)', () => {
    expect(enhance(new Uint8ClampedArray(10 * 7 * 4), 10, 7, PASSES[2])).toMatchObject({ width: 10, height: 7 })
    expect(enhance(new Uint8ClampedArray(10 * 7 * 4), 10, 7, PASSES[2], 2)).toMatchObject({ width: 10, height: 4 })
  })
})

describe('USB barcode scanner (keyboard bursts)', () => {
  const feed = (buf: ReturnType<typeof createKeyboardScanBuffer>, keys: string[], gapMs: number, clock: { t: number }) => {
    let out: string | null = null
    for (const k of keys) {
      clock.t += gapMs
      out = buf.key(k) ?? out
    }
    return out
  }
  it('recognises a fast burst ending with Enter', () => {
    const clock = { t: 0 }
    const buf = createKeyboardScanBuffer({ now: () => clock.t })
    expect(feed(buf, [...'8964000020203', 'Enter'], 8, clock)).toBe('8964000020203')
  })
  it('keeps capital letters of Code 128 (Shift is ignored)', () => {
    const clock = { t: 0 }
    const buf = createKeyboardScanBuffer({ now: () => clock.t })
    expect(feed(buf, ['Shift', 'I', 'Shift', 'N', 'Shift', 'V', '-', 'P', '4', '-', '0', '0', '1', 'Enter'], 5, clock)).toBe('INV-P4-001')
  })
  it('ignores ordinary typing and short bursts', () => {
    const clock = { t: 0 }
    const buf = createKeyboardScanBuffer({ now: () => clock.t })
    expect(feed(buf, [...'8964000020203', 'Enter'], 150, clock)).toBeNull() // human speed
    expect(feed(buf, [...'123', 'Enter'], 5, clock)).toBeNull() // too short
  })
})

describe('barcode-like pattern (feedback only)', () => {
  const W = 320
  const H = 160
  const frame = (paint: (x: number, y: number) => number) => {
    const d = new Uint8ClampedArray(W * H * 4)
    for (let y = 0; y < H; y++)
      for (let x = 0; x < W; x++) {
        const v = paint(x, y)
        const i = (y * W + x) * 4
        d[i] = d[i + 1] = d[i + 2] = v
        d[i + 3] = 255
      }
    return d
  }
  // Bars 2–5 px wide, 120 px of barcode, like an EAN-13 at ~1.3 px per module.
  const widths = [2, 3, 2, 5, 2, 4, 3, 2, 5, 3, 2, 2, 4, 3, 5, 2, 3, 4, 2, 3, 2, 5, 3, 2, 4, 2, 3, 5, 2, 3, 2, 4, 3, 2, 3, 2, 4, 5, 2, 3]
  const barcode = (x: number, y: number) => {
    if (y < 40 || y >= 120 || x < 100) return 200
    let pos = 100
    for (let i = 0; i < widths.length; i++) {
      if (x < pos + widths[i]) return i % 2 ? 200 : 40
      pos += widths[i]
    }
    return 200
  }
  it('finds bars and estimates their width', () => {
    const p = findBarcodeLike(frame(barcode), W, H)
    expect(p).not.toBeNull()
    expect(p!.widthPx).toBeGreaterThanOrEqual(80)
  })
  it('finds a barcode turned 90°', () => {
    expect(findBarcodeLike(frame((x, y) => barcode(y + 60, x - 60)), W, H)).not.toBeNull()
  })
  it('ignores a flat image, a single edge and a checkerboard (text-like)', () => {
    expect(findBarcodeLike(frame(() => 128), W, H)).toBeNull()
    expect(findBarcodeLike(frame((x) => (x < 160 ? 60 : 200)), W, H)).toBeNull()
    expect(findBarcodeLike(frame((x, y) => ((x >> 2) + (y >> 2)) % 2 ? 40 : 200), W, H)).toBeNull()
  })
  it('a readable EAN-13 needs about 190 px', () => {
    expect(MIN_READABLE_WIDTH_PX).toBe(190)
  })
})

describe('success tone', () => {
  it('never throws where audio is unavailable', () => {
    expect(() => {
      unlockAudio()
      playSuccessTone()
    }).not.toThrow()
  })
})
