/**
 * Barcode / QR scanning (implemented in Phase 3–4).
 *
 * USB scanners act as keyboards ("keyboard wedge"): they type the code very fast and finish
 * with Enter. Planned contents:
 * - useScanner.ts  global listener that distinguishes scanner bursts from human typing by
 *                  inter-key timing, and emits complete codes
 * - parse.ts       validate and parse batch codes ({WAREHOUSE}-{DEVICE}-{YYMMDD}-{SEQ})
 *
 * Intentionally empty in Phase 0.
 */
export {}
