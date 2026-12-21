import type { CaptureAvailability } from './ports.ts'

export type AppleMediaSnapshot = {
    availability: CaptureAvailability
    cancelsEcho: boolean
    reducedMotion: boolean
    narrow: boolean
    playedMs: number
    speakerOpen: boolean
    microphoneOpen: boolean
}

export type AppleMediaEvent =
    | { type: 'capture'; pcm: Uint8Array }
    | { type: 'interruption'; began: boolean; canResume: boolean }
    | { type: 'avatar'; face: 'still' | 'live' | 'stalled'; width: number; height: number; generation: number }

/** Native methods exported by the self-registering `DroverMedia` module. */
export type AppleMediaNative = {
    snapshot(): AppleMediaSnapshot
    playedMs(): number
    enqueue(pcmBase64: string): void
    flush(): void
    closeSpeaker(): void
    closeMicrophone(): void
    showStill(): void
    showStalled(): void
    showLive(jpegBase64: string, answer: number | null, audioMs: number | null): boolean
    requestMicrophone(): Promise<string>
    openSpeaker(): Promise<void>
    openMicrophone(): Promise<string>
    decodeSpeech?(audioBase64: string, contentType: string): Promise<string>
    subscribe?(listener: (event: AppleMediaEvent) => void): () => void
}

const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

export function bytesToBase64(bytes: Uint8Array): string {
    let out = ''
    for (let index = 0; index < bytes.byteLength; index += 3) {
        const first = bytes[index] ?? 0
        const second = bytes[index + 1]
        const third = bytes[index + 2]
        const triple = (first << 16) | ((second ?? 0) << 8) | (third ?? 0)
        out += alphabet[(triple >> 18) & 63]
        out += alphabet[(triple >> 12) & 63]
        out += second === undefined ? '=' : alphabet[(triple >> 6) & 63]
        out += third === undefined ? '=' : alphabet[triple & 63]
    }
    return out
}

export function base64ToBytes(value: string): Uint8Array {
    const clean = value.replace(/[\r\n]/g, '').replace(/=+$/, '')
    if (clean.length % 4 === 1) throw new Error('The audio chunk could not be read.')
    const out: number[] = []
    let buffer = 0
    let bits = 0
    for (const char of clean) {
        const index = alphabet.indexOf(char)
        if (index < 0) throw new Error('The audio chunk could not be read.')
        buffer = (buffer << 6) | index
        bits += 6
        if (bits >= 8) {
            bits -= 8
            out.push((buffer >> bits) & 0xff)
        }
    }
    return Uint8Array.from(out)
}

export function readAvailability(value: unknown): CaptureAvailability {
    if (value === 'ok' || value === 'permission' || value === 'missing' || value === 'failed') return value
    return 'failed'
}

type NativeModuleShape = {
    snapshot?: () => Partial<AppleMediaSnapshot>
    playedMs?: () => number
    enqueue?: (pcmBase64: string) => void
    flush?: () => void
    closeSpeaker?: () => void
    closeMicrophone?: () => void
    showStill?: () => void
    showStalled?: () => void
    showLive?: (jpegBase64: string, answer: number | null, audioMs: number | null) => boolean
    requestMicrophone?: () => Promise<string>
    openSpeaker?: () => Promise<void>
    openMicrophone?: () => Promise<string>
    decodeSpeech?: (audioBase64: string, contentType: string) => Promise<string>
}

type EmitterShape = {
    addListener(event: string, listener: (body: unknown) => void): { remove(): void }
}

/**
 * Adapts `NativeModules.DroverMedia` and a `NativeEventEmitter` to the call ports.
 * The host passes those objects. This file does not import React Native, so Node tests can load it.
 */
export function bindAppleMediaNative(module: NativeModuleShape | undefined, emitter?: EmitterShape): AppleMediaNative {
    if (!module) {
        return missingNative()
    }
    return {
        snapshot() {
            const seen = module.snapshot?.() ?? {}
            return {
                availability: readAvailability(seen.availability),
                cancelsEcho: seen.cancelsEcho !== false,
                reducedMotion: seen.reducedMotion === true,
                narrow: seen.narrow === true,
                playedMs: Number.isFinite(seen.playedMs) ? Number(seen.playedMs) : 0,
                speakerOpen: seen.speakerOpen === true,
                microphoneOpen: seen.microphoneOpen === true,
            }
        },
        playedMs() {
            const value = module.playedMs?.()
            return Number.isFinite(value) ? Number(value) : 0
        },
        enqueue(pcmBase64) {
            module.enqueue?.(pcmBase64)
        },
        flush() {
            module.flush?.()
        },
        closeSpeaker() {
            module.closeSpeaker?.()
        },
        closeMicrophone() {
            module.closeMicrophone?.()
        },
        showStill() {
            module.showStill?.()
        },
        showStalled() {
            module.showStalled?.()
        },
        showLive(jpegBase64, answer, audioMs) {
            return module.showLive?.(jpegBase64, answer, audioMs) === true
        },
        async requestMicrophone() {
            return (await module.requestMicrophone?.()) ?? 'failed'
        },
        async openSpeaker() {
            if (!module.openSpeaker) throw new Error('Apple playback is unavailable on this host.')
            await module.openSpeaker()
        },
        async openMicrophone() {
            return (await module.openMicrophone?.()) ?? 'failed'
        },
        async decodeSpeech(audioBase64, contentType) {
            if (!module.decodeSpeech) throw new Error('Apple speech decode is unavailable on this host.')
            return await module.decodeSpeech(audioBase64, contentType)
        },
        subscribe(listener) {
            if (!emitter) return () => {}
            const capture = emitter.addListener('droverMediaCapture', (body) => {
                if (typeof body !== 'string') return
                listener({ type: 'capture', pcm: base64ToBytes(body) })
            })
            const interruption = emitter.addListener('droverMediaInterruption', (body) => {
                const record = body && typeof body === 'object' ? (body as { began?: unknown; canResume?: unknown }) : {}
                listener({ type: 'interruption', began: record.began === true, canResume: record.canResume === true })
            })
            const avatar = emitter.addListener('droverMediaAvatar', (body) => {
                const record =
                    body && typeof body === 'object'
                        ? (body as { face?: unknown; width?: unknown; height?: unknown; generation?: unknown })
                        : {}
                const face = record.face === 'live' || record.face === 'stalled' ? record.face : 'still'
                listener({
                    type: 'avatar',
                    face,
                    width: Number(record.width) || 0,
                    height: Number(record.height) || 0,
                    generation: Number(record.generation) || 0,
                })
            })
            return () => {
                capture.remove()
                interruption.remove()
                avatar.remove()
            }
        },
    }
}

function missingNative(): AppleMediaNative {
    return {
        snapshot() {
            return {
                availability: 'failed',
                cancelsEcho: true,
                reducedMotion: true,
                narrow: true,
                playedMs: 0,
                speakerOpen: false,
                microphoneOpen: false,
            }
        },
        playedMs() {
            return 0
        },
        enqueue() {},
        flush() {},
        closeSpeaker() {},
        closeMicrophone() {},
        showStill() {},
        showStalled() {},
        showLive() {
            return false
        },
        async requestMicrophone() {
            return 'failed'
        },
        async openSpeaker() {
            throw new Error('Apple playback is unavailable on this host.')
        },
        async openMicrophone() {
            return 'failed'
        },
        async decodeSpeech() {
            throw new Error('Apple speech decode is unavailable on this host.')
        },
    }
}
