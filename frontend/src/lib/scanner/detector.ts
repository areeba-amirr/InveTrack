import { type DetectedBarcode, type Detector, SCAN_FORMATS, type ScanFormat } from './camera'

/** zxing-cpp's names for the product formats, and the names the rest of the scanner uses. */
const ZXING_FORMATS = { EAN13: 'ean_13', EAN8: 'ean_8', UPCA: 'upc_a', UPCE: 'upc_e', Code128: 'code_128' } as const satisfies Record<string, ScanFormat>

/** Reads barcodes from one prepared image with zxing-cpp. */
export interface ZXingReader {
  /** `minLineCount`: scan lines that must decode identically before a 1D barcode is reported. */
  read(image: ImageData | Blob, minLineCount: number): Promise<DetectedBarcode[]>
}

type ReadBarcodes = typeof import('zxing-wasm/reader').readBarcodes

/** The reader on top of zxing-wasm's `readBarcodes` (separate so tests can use it in Node). */
export function createZXingReader(readBarcodes: ReadBarcodes): ZXingReader {
  const formats = Object.keys(ZXING_FORMATS) as (keyof typeof ZXING_FORMATS)[]
  return {
    async read(image, minLineCount) {
      const results = await readBarcodes(image, {
        formats,
        tryHarder: true,
        tryRotate: true,
        tryInvert: true,
        tryDownscale: true,
        textMode: 'Plain',
        minLineCount,
      })
      return results
        .filter((r) => r.isValid && r.text)
        .map((r) => ({ rawValue: r.text, format: ZXING_FORMATS[r.format as keyof typeof ZXING_FORMATS] ?? r.format }))
    },
  }
}

/**
 * Loads zxing-cpp compiled to WebAssembly (zxing-wasm). It is loaded only when the camera is first
 * started, and the .wasm file is served by InvTrack itself — never from a CDN — so it works
 * offline and under the site's Content-Security-Policy.
 *
 * zxing-wasm is called directly (not through the barcode-detector wrapper) because the wrapper
 * fixes `minLineCount` at 2, and tests showed blurred webcam frames then sometimes decode as a
 * different, valid-looking number. Each pass sets its own value (see enhance.ts).
 */
let loading: Promise<ZXingReader> | null = null

export function loadDetector(): Promise<ZXingReader> {
  loading ??= (async () => {
    const [{ prepareZXingModule, readBarcodes }, { default: wasmUrl }] = await Promise.all([
      import('zxing-wasm/reader'),
      import('zxing-wasm/reader/zxing_reader.wasm?url'),
    ])
    await prepareZXingModule({
      overrides: { locateFile: (path: string, prefix: string) => (path.endsWith('.wasm') ? wasmUrl : prefix + path) },
      fireImmediately: true,
    })
    return createZXingReader(readBarcodes)
  })().catch((err: unknown) => {
    loading = null // allow a retry
    throw err
  })
  return loading
}

/**
 * The browser's own BarcodeDetector, if it reads all the product formats (Chrome on Android and
 * macOS; not on Windows or Linux desktops). Null otherwise.
 */
export async function loadNativeDetector(): Promise<Detector | null> {
  const Native = (globalThis as { BarcodeDetector?: { new (o: { formats: string[] }): Detector; getSupportedFormats(): Promise<string[]> } }).BarcodeDetector
  if (!Native) return null
  try {
    const supported = await Native.getSupportedFormats()
    if (!SCAN_FORMATS.every((f) => supported.includes(f))) return null
    return new Native({ formats: [...SCAN_FORMATS] })
  } catch {
    return null
  }
}
