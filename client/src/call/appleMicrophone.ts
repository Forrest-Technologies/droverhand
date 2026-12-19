import { readAvailability, type AppleMediaNative } from './appleMedia.ts'
import type { CaptureAvailability, MicrophonePort } from './ports.ts'

export type AppleMicrophonePort = MicrophonePort & {
    refresh(): Promise<CaptureAvailability>
}

/**
 * Apple capture port. Permission, a missing device, and a failed start stay here.
 * Mute and the echo guard stay in the shared call session.
 */
export function createAppleMicrophone(native: AppleMediaNative, availability: CaptureAvailability): AppleMicrophonePort {
    let current = availability
    let opened = false
    let stop: (() => void) | undefined
    const port: AppleMicrophonePort = {
        get availability() {
            return current
        },
        async refresh() {
            current = readAvailability(native.snapshot().availability)
            return current
        },
        async open(onPcm) {
            if (current !== 'ok') return current
            stop?.()
            stop = native.subscribe?.((event) => {
                if (event.type === 'capture' && opened) onPcm(event.pcm)
            })
            try {
                const result = readAvailability(await native.openMicrophone())
                if (result !== 'ok') {
                    current = result
                    opened = false
                    native.closeMicrophone()
                    stop?.()
                    stop = undefined
                    return result
                }
                opened = true
                return
            } catch {
                current = 'failed'
                opened = false
                native.closeMicrophone()
                stop?.()
                stop = undefined
                return 'failed'
            }
        },
        close() {
            opened = false
            stop?.()
            stop = undefined
            native.closeMicrophone()
        },
    }
    return port
}
