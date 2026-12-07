/**
 * Product photo (upload or take a photo) and product barcodes (scan with the camera, a USB
 * scanner or type) for the product form, plus the thumbnail shown in lists.
 *
 * Only one camera is used at a time: the form passes which one is active ("photo" or "barcode").
 * Every camera stream is stopped when its panel closes, the dialog closes, the page changes or
 * the tab is hidden.
 */
import { useQuery } from '@tanstack/react-query'
import { Camera, CameraOff, Check, ImageOff, ImagePlus, Loader2, Package, Plus, RefreshCw, RotateCcw, ScanBarcode, SwitchCamera, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { api, ApiError } from '@/lib/api/client'
import type { BarcodeCheck } from '@/lib/api/types'
import { errorMessage } from '@/lib/forms'
import { findSameBarcode, IMAGE_ACCEPT, imageFileProblem, MAX_BARCODES } from '@/lib/productMedia'
import { type CameraProblem, cameraProblem, cameraSupport, cleanCode, FORMAT_LABELS, playSuccessTone, stopStream, unlockAudio } from '@/lib/scanner'
import { barcodeProblem } from '@/lib/stock'
import { cn } from '@/lib/utils'

import { CameraScannerView, useCameraScanner } from './camera-scanner'

/** Which camera the product form is using. */
export type ActiveCamera = 'photo' | 'barcode' | null

// ------------------------------------------------------------------ showing a product photo

/** An object URL for the product's stored photo (fetched with the user's session). */
export function useProductImageUrl(productId: string, imageKey: string | null, size: 'full' | 'thumb') {
  const q = useQuery({
    // The key changes with every new photo, so a cached photo is never stale.
    queryKey: ['product-image', productId, imageKey, size],
    queryFn: ({ signal }) => api.blob(`/products/${productId}/image`, { size, v: imageKey }, signal),
    enabled: !!imageKey,
    staleTime: Infinity,
    retry: 1,
  })
  const url = useMemo(() => (q.data ? URL.createObjectURL(q.data) : null), [q.data])
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  return { url, failed: q.isError, loading: q.isLoading }
}

/** Square product photo, or a placeholder when there is none (or it cannot be loaded). */
export function ProductThumb({ product, size = 'thumb', className }: { product: { id: string; name: string; image_key: string | null }; size?: 'full' | 'thumb'; className?: string }) {
  const { url, failed } = useProductImageUrl(product.id, product.image_key, size)
  return (
    <div className={cn('flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-md border bg-muted text-muted-foreground', className)}>
      {url ? (
        <img src={url} alt={product.name} className="size-full object-cover" />
      ) : product.image_key && !failed ? (
        <Loader2 className="size-4 animate-spin" aria-label="Loading photo" />
      ) : product.image_key ? (
        <ImageOff className="size-1/2 max-h-6 max-w-6" aria-label="Photo could not be loaded" />
      ) : (
        <Package className="size-1/2 max-h-8 max-w-8" aria-label="No photo" />
      )}
    </div>
  )
}

// ------------------------------------------------------------------ choosing a photo

/** What happens to the product's photo when the form is saved. */
export type ImageChange = { kind: 'keep' } | { kind: 'set'; file: Blob; url: string; source: 'upload' | 'camera' } | { kind: 'remove' }
export const KEEP_IMAGE: ImageChange = { kind: 'keep' }

/** Uploads or removes the photo after the product itself was saved. */
export async function saveImageChange(productId: string, change: ImageChange | undefined): Promise<void> {
  if (!change || change.kind === 'keep') return
  if (change.kind === 'remove') await api.delete(`/products/${productId}/image`)
  else await api.upload(`/products/${productId}/image`, change.file)
}

export function ProductImageField({
  product,
  value,
  onChange,
  camera,
  setCamera,
  disabled,
}: {
  product: { id: string; name: string; image_key: string | null } | null
  value: ImageChange
  onChange: (v: ImageChange) => void
  camera: ActiveCamera
  setCamera: (c: ActiveCamera) => void
  disabled?: boolean
}) {
  const fileRef = useRef<HTMLInputElement>(null)
  const [error, setError] = useState<string | null>(null)
  const saved = useProductImageUrl(product?.id ?? '', product?.image_key ?? null, 'full')

  // A chosen photo's preview URL is released when it is replaced, removed or the form closes.
  useEffect(() => () => { if (value.kind === 'set') URL.revokeObjectURL(value.url) }, [value])

  const choose = (file: File | undefined) => {
    if (!file) return
    const problem = imageFileProblem(file)
    if (problem) {
      setError(problem)
      return
    }
    setError(null)
    onChange({ kind: 'set', file, url: URL.createObjectURL(file), source: 'upload' })
  }

  const hasSaved = !!product?.image_key
  const preview = value.kind === 'set' ? value.url : value.kind === 'keep' && hasSaved ? saved.url : null
  const showsPhoto = value.kind === 'set' || (value.kind === 'keep' && hasSaved)
  const status =
    value.kind === 'set' ? (value.source === 'camera' ? 'New photo (taken with the camera): saved when you save the product.' : 'New photo: saved when you save the product.')
    : value.kind === 'remove' ? 'The photo will be removed when you save the product.'
    : hasSaved ? null : 'No photo yet.'

  return (
    <div className="flex flex-col gap-2">
      <Label>Product photo</Label>
      <div className="flex flex-wrap items-start gap-4">
        <div className="flex size-32 shrink-0 items-center justify-center overflow-hidden rounded-md border bg-muted text-muted-foreground">
          {preview ? (
            <img
              src={preview}
              alt="Product photo preview"
              className="size-full object-cover"
              onError={() => {
                if (value.kind === 'set') {
                  setError('This file could not be read as an image. Choose another JPG, PNG or WebP file.')
                  onChange(KEEP_IMAGE)
                }
              }}
            />
          ) : showsPhoto && !saved.failed ? (
            <Loader2 className="size-5 animate-spin" aria-label="Loading photo" />
          ) : showsPhoto ? (
            <ImageOff className="size-8" aria-label="The saved photo could not be loaded" />
          ) : (
            <Package className="size-10" aria-label="No photo" />
          )}
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => fileRef.current?.click()}>
              <ImagePlus /> {showsPhoto ? 'Replace with a file' : 'Upload photo'}
            </Button>
            <Button type="button" variant="outline" size="sm" disabled={disabled || camera === 'photo'} onClick={() => { setError(null); setCamera('photo') }}>
              <Camera /> Take photo
            </Button>
            {value.kind === 'set' ? (
              <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={() => onChange(KEEP_IMAGE)}>
                <X /> {hasSaved ? 'Keep the current photo' : 'Clear'}
              </Button>
            ) : null}
            {value.kind === 'keep' && hasSaved ? (
              <Button type="button" variant="ghost" size="sm" className="text-destructive" disabled={disabled} onClick={() => onChange({ kind: 'remove' })}>
                <Trash2 /> Remove photo
              </Button>
            ) : null}
            {value.kind === 'remove' ? (
              <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={() => onChange(KEEP_IMAGE)}>
                <RotateCcw /> Undo remove
              </Button>
            ) : null}
          </div>
          <p className="text-xs text-muted-foreground">JPG, PNG or WebP, up to 5 MB. Optional.</p>
          {status ? <p className="text-sm text-muted-foreground" aria-live="polite">{status}</p> : null}
          {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
          <input
            ref={fileRef}
            type="file"
            accept={IMAGE_ACCEPT}
            className="hidden"
            aria-label="Choose a product photo"
            onChange={(e) => {
              choose(e.target.files?.[0])
              e.target.value = '' // choosing the same file again still triggers a change
            }}
          />
        </div>
      </div>
      {camera === 'photo' ? (
        <PhotoCapture
          onCancel={() => setCamera(null)}
          onUse={(blob) => {
            setError(null)
            onChange({ kind: 'set', file: blob, url: URL.createObjectURL(blob), source: 'camera' })
            setCamera(null)
          }}
        />
      ) : null}
    </div>
  )
}

// ------------------------------------------------------------------ taking a photo

const PHOTO_HELP: Record<CameraProblem, string> = {
  insecure: 'Browsers only allow the camera on https:// addresses or on http://localhost. Upload a photo file instead.',
  unsupported: 'This browser cannot use the camera. Upload a photo file instead.',
  denied: 'Camera permission was refused. Allow the camera for this site (camera or lock icon in the address bar) and press Try again, or upload a photo file.',
  'no-camera': 'No camera was found on this device. Upload a photo file instead.',
  busy: 'The camera is in use by another app or tab. Close it and press Try again, or upload a photo file.',
  reader: 'The camera could not be started. Press Try again, or upload a photo file.',
  failed: 'The camera could not be started. Press Try again, or upload a photo file.',
}

type PhotoState = { state: 'starting' } | { state: 'live' } | { state: 'captured'; blob: Blob; url: string } | { state: 'problem'; problem: CameraProblem }

/** Live camera preview → Capture → Use photo / Retake / Cancel. Mounted only while open. */
function PhotoCapture({ onUse, onCancel }: { onUse: (blob: Blob) => void; onCancel: () => void }) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const runRef = useRef(0)
  const [state, setState] = useState<PhotoState>({ state: 'starting' })
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([])
  const [deviceId, setDeviceId] = useState<string | undefined>(undefined)
  const [mirrored, setMirrored] = useState(false)

  const stop = useCallback(() => {
    runRef.current++
    stopStream(streamRef.current)
    streamRef.current = null
    if (videoRef.current) videoRef.current.srcObject = null
  }, [])

  const start = useCallback(
    async (wanted?: string) => {
      stop()
      const run = runRef.current
      setState({ state: 'starting' })
      const unsupported = cameraSupport({ secure: window.isSecureContext, mediaDevices: navigator.mediaDevices })
      if (unsupported) return setState({ state: 'problem', problem: unsupported })
      try {
        const size = { width: { ideal: 1920 }, height: { ideal: 1080 } }
        const stream = await navigator.mediaDevices.getUserMedia({ video: wanted ? { deviceId: { exact: wanted }, ...size } : { facingMode: { ideal: 'environment' }, ...size }, audio: false })
        if (run !== runRef.current) return stopStream(stream) // closed or restarted meanwhile
        streamRef.current = stream
        const video = videoRef.current
        if (!video) return stop()
        video.srcObject = stream
        await video.play()
        if (run !== runRef.current) return
        setMirrored(stream.getVideoTracks()[0]?.getSettings().facingMode !== 'environment')
        setState({ state: 'live' })
        navigator.mediaDevices
          .enumerateDevices()
          .then((all) => setDevices(all.filter((d) => d.kind === 'videoinput')))
          .catch(() => setDevices([]))
      } catch (err) {
        if (run !== runRef.current) return
        stop()
        setState({ state: 'problem', problem: cameraProblem(err) })
      }
    },
    [stop],
  )

  const onCancelRef = useRef(onCancel)
  useEffect(() => {
    onCancelRef.current = onCancel
  }, [onCancel])

  // Opening the panel (a click) starts the camera; closing it or leaving the page stops it.
  useEffect(() => {
    void start()
    const onHide = () => {
      if (document.hidden) {
        stop()
        onCancelRef.current()
      }
    }
    document.addEventListener('visibilitychange', onHide)
    return () => {
      document.removeEventListener('visibilitychange', onHide)
      stop()
    }
  }, [start, stop])

  // Release a captured still's preview URL when it is replaced or the panel closes.
  useEffect(() => () => { if (state.state === 'captured') URL.revokeObjectURL(state.url) }, [state])

  const capture = () => {
    const video = videoRef.current
    if (!video || !video.videoWidth) return
    const canvas = document.createElement('canvas')
    canvas.width = video.videoWidth
    canvas.height = video.videoHeight
    canvas.getContext('2d')?.drawImage(video, 0, 0)
    canvas.toBlob(
      (blob) => {
        if (!blob) return setState({ state: 'problem', problem: 'failed' })
        stop() // the still is taken: the camera light goes off
        setState({ state: 'captured', blob, url: URL.createObjectURL(blob) })
      },
      'image/jpeg',
      0.9,
    )
  }

  const switchCamera = () => {
    if (devices.length < 2) return
    const current = streamRef.current?.getVideoTracks()[0]?.getSettings().deviceId ?? deviceId
    const i = devices.findIndex((d) => d.deviceId === current)
    const next = devices[(i + 1) % devices.length].deviceId
    setDeviceId(next)
    void start(next)
  }

  const cancel = () => {
    stop()
    onCancel()
  }

  return (
    <div className="flex flex-col gap-3 rounded-md border p-3" role="group" aria-label="Take a product photo">
      <div className={cn('relative aspect-video overflow-hidden rounded-md bg-black', state.state === 'problem' && 'hidden')}>
        <video ref={videoRef} className={cn('size-full object-contain', mirrored && '-scale-x-100', state.state === 'captured' && 'hidden')} muted playsInline aria-label="Camera preview" />
        {state.state === 'captured' ? <img src={state.url} alt="Captured product photo" className="size-full object-contain" /> : null}
        {state.state === 'starting' ? (
          <div className="absolute inset-0 flex items-center justify-center gap-2 text-sm text-white"><Loader2 className="size-4 animate-spin" /> Starting camera…</div>
        ) : null}
      </div>
      {state.state === 'problem' ? (
        <div role="alert" className="flex gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm">
          <CameraOff className="mt-0.5 size-4 shrink-0 text-destructive" />
          <p>{PHOTO_HELP[state.problem]}</p>
        </div>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {state.state === 'live' ? (
          <>
            <Button type="button" size="sm" onClick={capture}><Camera /> Capture</Button>
            {devices.length > 1 ? <Button type="button" size="sm" variant="outline" onClick={switchCamera}><SwitchCamera /> Switch camera</Button> : null}
          </>
        ) : null}
        {state.state === 'captured' ? (
          <>
            <Button type="button" size="sm" onClick={() => onUse(state.blob)}><Check /> Use photo</Button>
            <Button type="button" size="sm" variant="outline" onClick={() => void start(deviceId)}><RotateCcw /> Retake</Button>
          </>
        ) : null}
        {state.state === 'problem' && state.problem !== 'insecure' && state.problem !== 'unsupported' ? (
          <Button type="button" size="sm" variant="outline" onClick={() => void start(deviceId)}><RefreshCw /> Try again</Button>
        ) : null}
        <Button type="button" size="sm" variant="ghost" onClick={cancel}><X /> Cancel</Button>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ barcodes

type Notice = { tone: 'success' | 'info' | 'error'; text: string }

const NOTICE_STYLE: Record<Notice['tone'], string> = {
  success: 'border-emerald-500/40 bg-emerald-500/10',
  info: 'border-sky-500/40 bg-sky-500/10',
  error: 'border-destructive/40 bg-destructive/5 text-destructive',
}

/**
 * The product's barcodes. Each is checked when it is added: a barcode another product already
 * has is refused (with that product's name), and one already in the list is not added twice.
 * The list is saved with the product. A barcode identifies the product, not a packet: scanning
 * ten identical packets adds one barcode.
 */
export function BarcodeListField({
  productId,
  savedCodes,
  value,
  onChange,
  camera,
  setCamera,
  error,
  disabled,
}: {
  productId: string | null
  /** The barcodes saved before this edit (to mark new ones). */
  savedCodes: readonly string[]
  value: string[]
  onChange: (v: string[]) => void
  camera: ActiveCamera
  setCamera: (c: ActiveCamera) => void
  error?: string
  disabled?: boolean
}) {
  const [typed, setTyped] = useState('')
  const [checking, setChecking] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)
  const valueRef = useRef(value)
  useEffect(() => {
    valueRef.current = value
  }, [value])

  /** Checks and adds one code. 'block': handled (do not read it again while in view). */
  const add = useCallback(
    async (raw: string, source: 'camera' | 'typed'): Promise<'block' | 'retry'> => {
      const code = cleanCode(raw)
      if (!code) {
        setNotice({ tone: 'error', text: 'Enter a barcode.' })
        return 'block'
      }
      const problem = barcodeProblem(code)
      if (problem) {
        setNotice({ tone: 'error', text: `${code}: ${problem}` })
        return 'block'
      }
      const twin = findSameBarcode(valueRef.current, code)
      if (twin) {
        setNotice({ tone: 'info', text: twin === code ? `Barcode ${code} is already registered for this product.` : `Barcode ${code} is already registered for this product (as ${twin}).` })
        return 'block'
      }
      if (valueRef.current.length >= MAX_BARCODES) {
        setNotice({ tone: 'error', text: `A product can have at most ${MAX_BARCODES} barcodes.` })
        return 'block'
      }
      setChecking(true)
      try {
        const res = await api.get<BarcodeCheck>('/product-barcodes/check', { code, product_id: productId ?? undefined })
        if (res.status === 'other_product' && res.product) {
          const as = res.registered_as && res.registered_as !== code ? ` (as ${res.registered_as})` : ''
          setNotice({ tone: 'error', text: `Barcode ${code}${as} is already assigned to product ${res.product.sku} · ${res.product.name}${res.product.is_active ? '' : ' (inactive)'}. It was not added.` })
          return 'block'
        }
        if (findSameBarcode(valueRef.current, code)) return 'block' // added meanwhile
        onChange([...valueRef.current, code])
        valueRef.current = [...valueRef.current, code]
        if (source === 'camera') playSuccessTone() // only for a newly added barcode
        setNotice({ tone: 'success', text: `Added barcode ${code}.` })
        return 'block'
      } catch (err) {
        if (err instanceof ApiError && err.status === 422) {
          setNotice({ tone: 'error', text: `${code} is not a valid barcode.` })
          return 'block'
        }
        setNotice({ tone: 'error', text: `Could not check barcode ${code}: ${errorMessage(err)} Try again.` })
        return 'retry'
      } finally {
        setChecking(false)
      }
    },
    [onChange, productId],
  )

  const onCode = useCallback((code: string) => add(code, 'camera'), [add])
  const cam = useCameraScanner(onCode)
  const scanning = camera === 'barcode'
  // Start / stop only when the scanner panel opens / closes (not when the camera is switched).
  const camRef = useRef(cam)
  useEffect(() => {
    camRef.current = cam
  })
  useEffect(() => {
    if (scanning) void camRef.current.start()
    else camRef.current.stop()
  }, [scanning])

  const remove = (code: string) => {
    onChange(value.filter((c) => c !== code))
    cam.resetGate() // it may be scanned again
    setNotice({ tone: 'info', text: savedCodes.includes(code) ? `Barcode ${code} will be removed when you save.` : `Removed barcode ${code}.` })
  }

  const submitTyped = () => {
    if (checking || !typed.trim()) return
    const entered = cleanCode(typed)
    // Cleared once it is in the list; a refused or mistyped code stays for correction.
    void add(entered, 'typed').then(() => {
      if (findSameBarcode(valueRef.current, entered)) setTyped('')
    })
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <Label htmlFor="barcode-entry">Product barcodes</Label>
        <span className="text-xs text-muted-foreground">{value.length === 1 ? '1 barcode' : `${value.length} barcodes`}</span>
      </div>
      <p className="text-xs text-muted-foreground">
        Optional. Add every barcode this product is sold with (for example different pack designs or suppliers). A barcode identifies the product, not a packet: add it once, however many packets carry it. This does not change stock.
      </p>
      {value.length ? (
        <ul className="flex flex-col divide-y rounded-md border" aria-label="Barcodes of this product">
          {value.map((code) => (
            <li key={code} className="flex items-center justify-between gap-2 px-3 py-1.5">
              <span className="flex min-w-0 items-center gap-2">
                <span className="truncate font-mono text-sm">{code}</span>
                {!savedCodes.includes(code) ? <Badge variant="secondary">new</Badge> : null}
              </span>
              <Button type="button" variant="ghost" size="icon" className="size-7" disabled={disabled} aria-label={`Remove barcode ${code}`} onClick={() => remove(code)}>
                <X />
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="rounded-md border border-dashed px-3 py-2 text-sm text-muted-foreground">No barcodes yet.</p>
      )}
      <div className="flex gap-2">
        <Input
          id="barcode-entry"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => {
            unlockAudio()
            if (e.key === 'Enter') {
              e.preventDefault() // add the barcode, do not submit the form (USB scanners press Enter)
              submitTyped()
            }
          }}
          placeholder="Type a barcode or scan with a USB scanner"
          className="font-mono"
          autoComplete="off"
          spellCheck={false}
          maxLength={64}
          disabled={disabled}
          aria-invalid={!!error}
        />
        <Button type="button" variant="outline" disabled={disabled || checking || !typed.trim()} onClick={submitTyped}>
          {checking && !scanning ? <Loader2 className="animate-spin" /> : <Plus />} Add
        </Button>
      </div>
      {!scanning ? (
        <div>
          <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => { unlockAudio(); setNotice(null); setCamera('barcode') }}>
            <ScanBarcode /> Scan barcodes with the camera
          </Button>
        </div>
      ) : (
        <div className="flex flex-col gap-3 rounded-md border p-3" role="group" aria-label="Scan product barcodes">
          <p className="text-sm text-muted-foreground">Hold each barcode in the frame: every new one is added. Reads {['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128'].map((f) => FORMAT_LABELS[f]).join(', ')}.</p>
          <CameraScannerView cam={cam} busy={checking} />
          <div>
            <Button type="button" size="sm" variant="secondary" onClick={() => setCamera(null)}>
              <Check /> Done scanning
            </Button>
          </div>
        </div>
      )}
      {notice ? (
        <p role={notice.tone === 'error' ? 'alert' : 'status'} className={cn('rounded-md border px-3 py-2 text-sm', NOTICE_STYLE[notice.tone])}>
          {notice.text}
        </p>
      ) : null}
      {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
    </div>
  )
}
