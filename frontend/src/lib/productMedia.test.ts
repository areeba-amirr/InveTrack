import { describe, expect, it } from 'vitest'

import { barcodeKey, findSameBarcode, imageFileProblem, MAX_IMAGE_BYTES, sameBarcode } from './productMedia'

describe('imageFileProblem', () => {
  it('accepts JPG, PNG and WebP up to 5 MB', () => {
    for (const type of ['image/jpeg', 'image/png', 'image/webp', 'image/jpg']) expect(imageFileProblem({ type, size: 1000 })).toBeNull()
    expect(imageFileProblem({ type: 'image/png', size: MAX_IMAGE_BYTES })).toBeNull()
  })
  it('accepts a known extension when the browser gives no type', () => {
    expect(imageFileProblem({ type: '', size: 10, name: 'photo.JPEG' })).toBeNull()
  })
  it('refuses other types, empty and too large files', () => {
    expect(imageFileProblem({ type: 'image/gif', size: 10 })).toMatch(/JPG, PNG or WebP/)
    expect(imageFileProblem({ type: 'application/pdf', size: 10, name: 'x.pdf' })).toMatch(/JPG, PNG or WebP/)
    expect(imageFileProblem({ type: '', size: 10, name: 'notes.txt' })).toMatch(/JPG, PNG or WebP/)
    expect(imageFileProblem({ type: 'image/png', size: 0 })).toMatch(/empty/)
    expect(imageFileProblem({ type: 'image/jpeg', size: MAX_IMAGE_BYTES + 1 })).toMatch(/limit is 5 MB/)
  })
})

describe('same barcode in another form', () => {
  it('treats UPC-A, its EAN-13 form and its UPC-E form as one barcode', () => {
    expect(sameBarcode('620514022673', '0620514022673')).toBe(true)
    expect(barcodeKey('0620514022673')).toBe('620514022673')
    expect(sameBarcode('04252614', '042100005264')).toBe(true) // UPC-E and its UPC-A
    expect(sameBarcode('04252614', '0042100005264')).toBe(true)
  })
  it('keeps different numbers and other codes apart (exact, case-sensitive)', () => {
    expect(sameBarcode('8964000020203', '8964000020210')).toBe(false)
    expect(sameBarcode('5901234123457', '05901234123457')).toBe(false) // EAN-13 is not UPC-A
    expect(sameBarcode('Code128-a', 'CODE128-A')).toBe(false)
  })
  it('finds the matching entry in a list', () => {
    const list = ['8964000020203', '620514022673', 'C128-X']
    expect(findSameBarcode(list, '0620514022673')).toBe('620514022673')
    expect(findSameBarcode(list, '8964000020203')).toBe('8964000020203')
    expect(findSameBarcode(list, '7545424542222')).toBeUndefined()
  })
})
