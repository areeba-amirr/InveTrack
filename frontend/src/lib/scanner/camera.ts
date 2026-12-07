/**
 * Camera barcode scanning: the parts that do not need a browser, kept separate so they can be
 * unit-tested (support checks, error messages, duplicate-scan protection, detection loop).
 */

/** Product barcode formats the camera scanner reads. */
export const SCAN_FORMATS = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128'] as const
export type ScanFormat = (typeof SCAN_FORMATS)[number]

export const FORMAT_LABELS: Record<string, string> = {
  ean_13: 'EAN-13',
  ean_8: 'EAN-8',
  upc_a: 'UPC-A',
  upc_e: 'UPC-E',
  code_128: 'Code 128',
}

/** Why the camera cannot be used. */
export type CameraProblem = 'insecure' | 'unsupported' | 'denied' | 'no-camera' | 'busy' | 'reader' | 'failed'

/** Checks that need no permission prompt. `null` means the camera can be tried. */
export function cameraSupport(env: { secure: boolean; mediaDevices: { getUserMedia?: unknown } | undefined }): CameraProblem | null {
  // Browsers only expose the camera on secure pages (https:// or http://localhost).
  if (!env.secure) return 'insecure'
  if (!env.mediaDevices || typeof env.mediaDevices.getUserMedia !== 'function') return 'unsupported'
  return null
}

/** Maps a getUserMedia / playback error to a problem the user can act on. */
export function cameraProblem(err: unknown): CameraProblem {
  const name = typeof err === 'object' && err !== null && 'name' in err ? String((err as { name: unknown }).name) : ''
  switch (name) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
    case 'SecurityError':
      return 'denied'
    case 'NotFoundError':
    case 'DevicesNotFoundError':
    case 'OverconstrainedError':
      return 'no-camera'
    case 'NotReadableError':
    case 'TrackStartError':
    case 'AbortError':
      return 'busy'
    default:
      return 'failed'
  }
}

export const CAMERA_HELP: Record<CameraProblem, { title: string; text: string }> = {
  insecure: {
    title: 'The camera needs a secure address',
    text: 'Browsers only allow the camera on https:// addresses or on http://localhost. Open InvTrack that way to scan with the camera, or type the code below. A USB barcode scanner also works in the box below.',
  },
  unsupported: {
    title: 'This browser cannot use the camera',
    text: 'Use a current version of Chrome, Edge, Firefox or Safari to scan with the camera, or type the code below.',
  },
  denied: {
    title: 'Camera permission was refused',
    text: 'Allow the camera for this site (click the camera or lock icon in the address bar, or check the browser’s site settings), then press “Start camera” again. You can also type the code below.',
  },
  'no-camera': {
    title: 'No camera found',
    text: 'No camera is connected or available on this device. Connect a camera, or type the code below.',
  },
  busy: {
    title: 'The camera is in use',
    text: 'Another app or browser tab is using the camera. Close it and press “Start camera” again, or type the code below.',
  },
  reader: {
    title: 'The barcode reader could not be loaded',
    text: 'Reload the page and try again. You can still type the code below.',
  },
  failed: {
    title: 'The camera could not be started',
    text: 'Press “Start camera” to try again, or type the code below.',
  },
}

/** Cleans a decoded or typed code: no surrounding spaces, no control characters. */
export function cleanCode(raw: string): string {
  // eslint-disable-next-line no-control-regex
  return raw.replace(/[\u0000-\u001f\u007f]/g, '').trim()
}

/**
 * Lets one scanned code through at a time. While a code is being looked up every other read
 * is ignored, and the same code is ignored again for `cooldownMs` after it was accepted, so a
 * barcode held in front of the camera is submitted once.
 */
export function createScanGate({ cooldownMs = 3000, now = () => Date.now() }: { cooldownMs?: number; now?: () => number } = {}) {
  let busy = false
  let last = ''
  let lastAt = Number.NEGATIVE_INFINITY
  const blocked = new Set<string>()
  return {
    /** True if this code should be looked up now; it then stays busy until `release()`. */
    tryAccept(code: string): boolean {
      if (busy || !code || blocked.has(code)) return false
      const t = now()
      if (code === last && t - lastAt < cooldownMs) return false
      busy = true
      last = code
      lastAt = t
      return true
    },
    release() {
      busy = false
    },
    /** Never accept this code again (until `reset()`): e.g. a barcode that matches no product,
     *  so holding it in front of the camera does not look it up over and over. */
    block(code: string) {
      blocked.add(code)
    },
    /** Forget the last code (the user asked to scan another product). */
    reset() {
      busy = false
      last = ''
      lastAt = Number.NEGATIVE_INFINITY
      blocked.clear()
    },
    get busy() {
      return busy
    },
  }
}
export type ScanGate = ReturnType<typeof createScanGate>

export interface DetectedBarcode {
  rawValue: string
  format: string
  /** Which reading pass produced it (see enhance.ts); absent for plain detectors. */
  pass?: string
}

/** Passes whose reads are used at once; reads from other passes need confirmation. */
export const TRUSTED_PASSES = new Set(['full frame', 'native'])

/**
 * Confirms reads before they are used, so a blurred or sharpened frame that decodes as a
 * different, valid-looking number never opens the wrong product. Every read is recorded
 * (including reads of codes already looked up or blocked).
 *
 * - A read from a trusted pass (the unprocessed frame, the browser's own detector, or a detector
 *   that does not report passes) is used immediately.
 * - A read of X from an enhancement pass is used once, within `windowMs`:
 *   1. X has been read on two frames by different passes, or on three frames by one pass (a
 *      barcode that only one pass can decode is still accepted, on its third read; a wrong value
 *      from one pass's artefact was seen read twice in a real-browser test),
 *   2. no trusted pass read a different value (the plain frame is the reference), and
 *   3. X was read more often than any other value, and
 *   4. no other value was accepted in the last `holdMs` (the barcode just read is still in view;
 *      a different enhanced read then is far more likely an artefact than a new product. Each
 *      read of the held code extends the hold, so moving to a new product is only delayed until
 *      the old one leaves the frame, and a plain-frame read of the new one is used at once).
 *
 * Measured on 70 simulated long exposures (fresh seeds, 60 frames each, all five formats) with
 * the minLineCount settings in enhance.ts: this rule read 57/70 and accepted no wrong value;
 * requiring two *different* passes read 53/70 (it never accepts a barcode only one pass can
 * decode). The earlier settings (minLineCount 2, two different passes) read 61/70 but accepted
 * a wrong value in 4. In real-browser tests (looping video) a wrong value WAS accepted with
 * minLineCount 8 on the sharpening passes, which is why they now use 12; with 12, a wrong
 * value was still accepted once, seconds after the true code had been read (looping video):
 * rule 4 rejects exactly that.
 */
export function createConfirmer({ windowMs = 2000, holdMs = 3000, now = () => Date.now() }: { windowMs?: number; holdMs?: number; now?: () => number } = {}) {
  let seen: { code: string; pass: string; at: number }[] = []
  let held: { code: string; at: number } | null = null
  const accept = (code: string, t: number) => {
    held = { code, at: t }
    return true
  }
  return {
    confirm(code: string, pass: string | undefined): boolean {
      const t = now()
      const trusted = pass === undefined || TRUSTED_PASSES.has(pass)
      seen = seen.filter((s) => t - s.at <= windowMs)
      seen.push({ code, pass: trusted ? 'full frame' : (pass as string), at: t })
      if (trusted) return accept(code, t)
      if (held && held.code === code) return accept(code, t) // the same barcode, still in view
      if (held && t - held.at <= holdMs) return false
      const counts = new Map<string, number>()
      for (const s of seen) counts.set(s.code, (counts.get(s.code) ?? 0) + 1)
      const mine = counts.get(code) ?? 0
      const passes = new Set(seen.filter((s) => s.code === code).map((s) => s.pass)).size
      if (mine < (passes >= 2 ? 2 : 3)) return false
      if (seen.some((s) => TRUSTED_PASSES.has(s.pass) && s.code !== code)) return false
      if (![...counts].every(([c, n]) => c === code || n < mine)) return false
      return accept(code, t)
    },
    reset() {
      seen = []
      held = null
    },
  }
}
export interface Detector {
  detect(source: never): Promise<DetectedBarcode[]>
}

/**
 * Reads frames continuously until `signal` aborts; only one frame is decoded at a time. Each
 * decoded code is cleaned and passed through the gate; accepted codes go to `onCode`.
 * A frame that fails to decode is reported to `onError` (never silently ignored) and scanning
 * simply continues with the next frame; the caller decides when repeated errors mean the
 * reader is broken. `onFrame` is told about every frame decoded without error.
 */
export async function runScanLoop({
  detector,
  source,
  gate,
  onCode,
  onError,
  onFrame,
  confirmer = createConfirmer(),
  signal,
  isReady = () => true,
  wait = (ms) => new Promise((r) => setTimeout(r, ms)),
  intervalMs = 30,
}: {
  detector: Detector
  source: unknown
  gate: ScanGate
  onCode: (code: string, format: string) => void
  onError?: (err: unknown) => void
  onFrame?: (found: DetectedBarcode[]) => void
  confirmer?: ReturnType<typeof createConfirmer>
  signal: AbortSignal
  isReady?: () => boolean
  wait?: (ms: number) => Promise<void>
  intervalMs?: number
}): Promise<void> {
  while (!signal.aborted) {
    if (isReady() && !gate.busy) {
      let found: DetectedBarcode[] = []
      try {
        found = await detector.detect(source as never)
        if (!signal.aborted) onFrame?.(found)
      } catch (err) {
        if (!signal.aborted) onError?.(err)
        found = []
      }
      if (signal.aborted) return
      for (const b of found) {
        const code = cleanCode(b.rawValue)
        if (!code || !confirmer.confirm(code, b.pass)) continue
        if (gate.tryAccept(code)) {
          onCode(code, b.format)
          break
        }
      }
    }
    await wait(intervalMs)
  }
}

/** Stops every track so the camera light turns off. Safe to call with null. */
export function stopStream(stream: { getTracks(): { stop(): void }[] } | null | undefined): void {
  stream?.getTracks().forEach((t) => t.stop())
}

/**
 * Video constraints: a chosen camera, or the rear camera on phones (any camera elsewhere).
 * 1080p where the camera has it: a barcode held far enough away to be in focus still gets
 * enough pixels per bar (below ~2 pixels per bar no decoder can read it).
 */
export function videoConstraints(deviceId?: string): MediaTrackConstraints {
  const size = { width: { ideal: 1920 }, height: { ideal: 1080 } }
  return deviceId ? { deviceId: { exact: deviceId }, ...size } : { facingMode: { ideal: 'environment' }, ...size }
}

/**
 * Turns on continuous autofocus (and auto exposure) where the camera supports it. Most laptop
 * webcams are fixed-focus and report nothing; phones usually support it. Returns what was set.
 */
export async function enableAutofocus(track: MediaStreamTrack | undefined): Promise<string[]> {
  if (!track || typeof track.getCapabilities !== 'function') return []
  const caps = track.getCapabilities() as Record<string, unknown>
  const wanted: Record<string, string> = {}
  const modes = (k: string) => (Array.isArray(caps[k]) ? (caps[k] as string[]) : [])
  if (modes('focusMode').includes('continuous')) wanted.focusMode = 'continuous'
  if (modes('exposureMode').includes('continuous')) wanted.exposureMode = 'continuous'
  if (!Object.keys(wanted).length) return []
  try {
    await track.applyConstraints({ advanced: [wanted as MediaTrackConstraintSet] })
    return Object.keys(wanted)
  } catch {
    return []
  }
}
