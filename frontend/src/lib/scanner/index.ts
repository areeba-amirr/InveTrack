/**
 * Barcode scanning (Phase 4).
 *
 * - camera.ts    support checks, error help, duplicate-scan gate, detection loop, autofocus
 * - enhance.ts   image passes that make blurred / small webcam barcodes readable
 * - reader.ts    grabs live video frames and decodes them, one pass per frame
 * - presence.ts  notices a barcode-like pattern that cannot be decoded (feedback only)
 * - feedback.ts  the short confirmation tone after a product is found
 * - keyboard.ts  recognises a USB barcode scanner typing anywhere on the page
 * - detector.ts  loads the WebAssembly barcode reader (zxing-cpp, served locally) and the browser's own one
 *
 * USB barcode scanners act as keyboards (they type the code and press Enter), so they work in
 * the Scan Product page's code box without any extra code.
 */
export * from './camera'
export { createZXingReader, loadDetector, loadNativeDetector, type ZXingReader } from './detector'
export * from './enhance'
export * from './feedback'
export * from './keyboard'
export * from './presence'
export { createFrameReader, type FrameStats } from './reader'
