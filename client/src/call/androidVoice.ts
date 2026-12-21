import { bytesFromBase64 } from '../androidLiveEntry.ts'
import type { CaptureAvailability } from './ports.ts'

export type AndroidVoiceSnapshot = {
    availability: CaptureAvailability
    cancelsEcho: boolean
    reducedMotion: boolean
    narrow: boolean
    playedMs: number
    speakerOpen: boolean
    microphoneOpen: boolean
}

export type AndroidVoiceEvent =
    | { type: 'capture'; pcm: Uint8Array }
    | { type: 'played'; playedMs: number }
    | { type: 'interruption'; began: boolean; canResume: boolean }

/** Native methods exported by the Android `DroverVoice` module. */
export type AndroidVoiceNative = {
    snapshot(): Promise<AndroidVoiceSnapshot>
    playedMs(): number
    enqueue(pcmBase64: string): void
    flush(): void
    closeSpeaker(): void
    closeMicrophone(): void
    requestMicrophone(): Promise<string>
    openSpeaker(): Promise<void>
    openMicrophone(): Promise<string>
    decodeSpeech?(audioBase64: string, contentType: string): Promise<string>
    showStill?(): void
    showStalled?(): void
    showLive?(jpegBase64: string, answer: number | null, audioMs: number | null): boolean
    subscribe?(listener: (event: AndroidVoiceEvent) => void): () => void
}

export type AndroidVoiceNativeModule = {
    snapshot?: () => Promise<Partial<AndroidVoiceSnapshot>> | Partial<AndroidVoiceSnapshot>
    playedMs?: () => number
    enqueue?: (pcmBase64: string) => void
    flush?: () => void
    closeSpeaker?: () => void
    closeMicrophone?: () => void
    requestMicrophone?: () => Promise<string>
    openSpeaker?: () => Promise<void>
    openMicrophone?: () => Promise<string>
    decodeSpeech?: (audioBase64: string, contentType: string) => Promise<string>
    showStill?: () => void
    showStalled?: () => void
    showLive?: (jpegBase64: string, answer: number | null, audioMs: number | null) => boolean
}

export type AndroidVoiceEmitter = {
    addListener(event: string, listener: (body: unknown) => void): { remove(): void }
}

export function readAndroidAvailability(value: unknown): CaptureAvailability {
    if (value === 'ok' || value === 'permission' || value === 'missing' || value === 'failed') return value
    return 'failed'
}

/**
 * Adapts `NativeModules.DroverVoice` and a `NativeEventEmitter` to the Android call ports.
 * Does not import React Native, so Node tests can load it directly.
 */
export function bindAndroidVoiceNative(
    module: AndroidVoiceNativeModule | undefined,
    emitter?: AndroidVoiceEmitter,
): AndroidVoiceNative {
    if (!usable(module)) {
        return missingNative()
    }
    let lastPlayedMs = 0

    return {
        async snapshot() {
            const seen = (await Promise.resolve(module.snapshot?.())) ?? {}
            const played = Number.isFinite(seen.playedMs) && Number(seen.playedMs) >= 0 ? Number(seen.playedMs) : 0
            if (seen.speakerOpen === true && played > lastPlayedMs) lastPlayedMs = played
            if (seen.speakerOpen === false) lastPlayedMs = 0
            return {
                availability: readAndroidAvailability(seen.availability),
                cancelsEcho: seen.cancelsEcho === true,
                reducedMotion: seen.reducedMotion === true,
                narrow: seen.narrow !== false,
                playedMs: played,
                speakerOpen: seen.speakerOpen === true,
                microphoneOpen: seen.microphoneOpen === true,
            }
        },
        playedMs() {
            if (typeof module.playedMs === 'function') {
                const direct = module.playedMs()
                if (Number.isFinite(direct) && direct >= 0) {
                    if (direct > lastPlayedMs) lastPlayedMs = direct
                    return lastPlayedMs
                }
            }
            return lastPlayedMs
        },
        enqueue(pcmBase64) {
            module.enqueue?.(pcmBase64)
        },
        flush() {
            module.flush?.()
        },
        closeSpeaker() {
            lastPlayedMs = 0
            module.closeSpeaker?.()
        },
        closeMicrophone() {
            module.closeMicrophone?.()
        },
        async requestMicrophone() {
            return (await module.requestMicrophone?.()) ?? 'failed'
        },
        async openSpeaker() {
            if (!module.openSpeaker) throw new Error('Android playback is unavailable on this host.')
            lastPlayedMs = 0
            await module.openSpeaker()
        },
        async openMicrophone() {
            return (await module.openMicrophone?.()) ?? 'failed'
        },
        async decodeSpeech(audioBase64, contentType) {
            if (!module.decodeSpeech) throw new Error('Android speech decode is unavailable on this host.')
            return await module.decodeSpeech(audioBase64, contentType)
        },
        ...(typeof module.showLive === 'function'
            ? {
                  showStill() {
                      module.showStill?.()
                  },
                  showStalled() {
                      module.showStalled?.()
                  },
                  showLive(jpegBase64: string, answer: number | null, audioMs: number | null) {
                      return module.showLive?.(jpegBase64, answer, audioMs) === true
                  },
              }
            : {}),
        subscribe(listener) {
            if (!emitter) return () => {}
            const capture = emitter.addListener('droverVoiceCapture', (body) => {
                if (typeof body !== 'string' || body.length === 0) return
                let pcm: Uint8Array
                try {
                    pcm = bytesFromBase64(body)
                } catch {
                    return
                }
                if (pcm.byteLength > 0) listener({ type: 'capture', pcm })
            })
            const played = emitter.addListener('droverVoicePlayed', (body) => {
                const value = typeof body === 'number' ? body : Number(body)
                if (!Number.isFinite(value) || value < 0) return
                if (value > lastPlayedMs) lastPlayedMs = value
                listener({ type: 'played', playedMs: lastPlayedMs })
            })
            const interruption = emitter.addListener('droverVoiceInterruption', (body) => {
                const record = body && typeof body === 'object' ? (body as { began?: unknown; canResume?: unknown }) : {}
                listener({ type: 'interruption', began: record.began === true, canResume: record.canResume === true })
            })
            return () => {
                capture.remove()
                played.remove()
                interruption.remove()
            }
        },
    }
}

function usable(module: AndroidVoiceNativeModule | undefined): module is AndroidVoiceNativeModule {
    return (
        typeof module?.snapshot === 'function' &&
        typeof module.requestMicrophone === 'function' &&
        typeof module.openSpeaker === 'function' &&
        typeof module.openMicrophone === 'function'
    )
}

function missingNative(): AndroidVoiceNative {
    return {
        async snapshot() {
            return {
                availability: 'failed',
                cancelsEcho: false,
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
        async requestMicrophone() {
            return 'failed'
        },
        async openSpeaker() {
            throw new Error('Android playback is unavailable on this host.')
        },
        async openMicrophone() {
            return 'failed'
        },
        async decodeSpeech() {
            throw new Error('Android speech decode is unavailable on this host.')
        },
    }
}
