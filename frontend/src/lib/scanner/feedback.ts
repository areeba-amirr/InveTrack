/**
 * The short "ting" played when a scan has found a product. Generated with the Web Audio API (no
 * sound file, works offline). Browsers only allow sound after the user has interacted with the
 * page, so `unlockAudio()` is called from clicks and key presses on the Scan Product page.
 */
type AudioCtor = new () => AudioContext

let ctx: AudioContext | null = null

function audio(): AudioContext | null {
  const Ctor = (globalThis as { AudioContext?: AudioCtor; webkitAudioContext?: AudioCtor }).AudioContext ?? (globalThis as { webkitAudioContext?: AudioCtor }).webkitAudioContext
  if (!Ctor) return null
  try {
    ctx ??= new Ctor()
  } catch {
    return null
  }
  return ctx
}

/** Call from a click / key handler so a later tone is allowed to play. */
export function unlockAudio(): void {
  const c = audio()
  if (c && c.state === 'suspended') c.resume().catch(() => {})
}

/** Two short rising tones. Never throws; silent where audio is unavailable or blocked. */
export function playSuccessTone(): void {
  const c = audio()
  if (!c) return
  try {
    if (c.state === 'suspended') c.resume().catch(() => {})
    const t = c.currentTime
    for (const [freq, delay] of [
      [1318.5, 0],
      [1975.5, 0.09],
    ] as const) {
      const osc = c.createOscillator()
      const gain = c.createGain()
      osc.type = 'sine'
      osc.frequency.value = freq
      gain.gain.setValueAtTime(0.0001, t + delay)
      gain.gain.exponentialRampToValueAtTime(0.25, t + delay + 0.01)
      gain.gain.exponentialRampToValueAtTime(0.0001, t + delay + 0.25)
      osc.connect(gain).connect(c.destination)
      osc.start(t + delay)
      osc.stop(t + delay + 0.27)
    }
  } catch {
    // Sound is a nicety; scanning works without it.
  }
}
