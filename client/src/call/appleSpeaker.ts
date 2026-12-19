import { bytesToBase64, type AppleMediaNative } from './appleMedia.ts'
import type { SpeakerPort } from './ports.ts'

export type AppleSpeakerPort = SpeakerPort & {
    interrupted: boolean
}

/**
 * Apple playback port. `playedMs` is the native speech clock.
 * `flush` is the interruption path the shared session already decides.
 */
export function createAppleSpeaker(native: AppleMediaNative, cancelsEcho: boolean): AppleSpeakerPort {
    let opened = false
    let interrupted = false
    const stop = native.subscribe?.((event) => {
        if (event.type !== 'interruption') return
        interrupted = event.began
    })
    const port: AppleSpeakerPort = {
        cancelsEcho,
        get interrupted() {
            return interrupted
        },
        async open() {
            await native.openSpeaker()
            opened = true
            interrupted = false
        },
        enqueue(pcm) {
            if (!opened || pcm.byteLength === 0) return
            native.enqueue(bytesToBase64(pcm))
        },
        flush() {
            native.flush()
        },
        playedMs() {
            return native.playedMs()
        },
        close() {
            opened = false
            native.closeSpeaker()
            stop?.()
        },
    }
    return port
}
