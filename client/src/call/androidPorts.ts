import { bytesToBase64 } from '../androidLiveEntry.ts'
import { createAndroidAvatar, type AndroidAvatarPort } from './androidAvatar.ts'
import { readAndroidAvailability, type AndroidVoiceNative } from './androidVoice.ts'
import { holdAudioForCall } from './audioHold.ts'
import type { CaptureAvailability, MicrophonePort, SpeakerPort } from './ports.ts'

export type AndroidMicrophonePort = MicrophonePort & {
    refresh(): Promise<CaptureAvailability>
}

export type AndroidSpeakerPort = SpeakerPort & {
    interrupted: boolean
}

export type { AndroidAvatarPort }

export type AndroidCallPorts = {
    microphone: AndroidMicrophonePort
    speaker: AndroidSpeakerPort
    avatar: AndroidAvatarPort
    close(): void
}

/**
 * Builds the host ports for one Android live voice call.
 * Permission is requested only when `requestPermission` is explicitly enabled after start.
 * Live faces stay withheld unless the caller passes `offersVideo` and `policyAllowsAvatar`
 * and the native module can decode a JPEG.
 */
export async function createAndroidCallPorts(
    native: AndroidVoiceNative,
    options: {
        requestPermission?: boolean
        offersVideo?: boolean
        policyAllowsAvatar?: boolean
    } = {},
): Promise<AndroidCallPorts> {
    // Ends any dictation first: this call's ports close the shared microphone as they go.
    const release = await holdAudioForCall()
    let snapshot
    try {
        if (options.requestPermission === true) {
            await native.requestMicrophone()
        }
        snapshot = await native.snapshot()
    } catch (error) {
        release()
        throw error
    }
    const microphone = createAndroidMicrophone(native, readAndroidAvailability(snapshot.availability))
    const speaker = createAndroidSpeaker(native, snapshot.cancelsEcho === true)
    const avatar = createAndroidAvatar(native, {
        reducedMotion: snapshot.reducedMotion === true,
        narrow: snapshot.narrow !== false,
        offersVideo: options.offersVideo === true,
        policyAllowsAvatar: options.policyAllowsAvatar === true,
        playedMs: () => speaker.playedMs(),
    })
    const flushSpeaker = speaker.flush.bind(speaker)
    speaker.flush = () => {
        flushSpeaker()
        avatar.dropPending()
    }
    let closed = false
    return {
        microphone,
        speaker,
        avatar,
        close() {
            // Once only: a second native close could reach a later recording.
            if (closed) return
            closed = true
            microphone.close()
            speaker.close()
            avatar.close()
            release()
        },
    }
}

export function createAndroidMicrophone(
    native: AndroidVoiceNative,
    availability: CaptureAvailability,
): AndroidMicrophonePort {
    let current = availability
    let opened = false
    let stop: (() => void) | undefined

    return {
        get availability() {
            return current
        },
        async refresh() {
            current = readAndroidAvailability((await native.snapshot()).availability)
            return current
        },
        async open(onPcm) {
            if (current !== 'ok') return current
            stop?.()
            stop = native.subscribe?.((event) => {
                if (event.type === 'capture' && opened) onPcm(event.pcm)
            })
            try {
                const result = readAndroidAvailability(await native.openMicrophone())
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
}

export function createAndroidSpeaker(native: AndroidVoiceNative, cancelsEcho: boolean): AndroidSpeakerPort {
    let opened = false
    let interrupted = false
    let stop: (() => void) | undefined

    return {
        cancelsEcho,
        get interrupted() {
            return interrupted
        },
        async open() {
            stop?.()
            stop = native.subscribe?.((event) => {
                if (event.type !== 'interruption') return
                interrupted = event.began
            })
            try {
                await native.openSpeaker()
                opened = true
                interrupted = false
            } catch (error) {
                opened = false
                stop?.()
                stop = undefined
                throw error
            }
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
            stop = undefined
        },
    }
}

export { bindAndroidVoiceNative, readAndroidAvailability } from './androidVoice.ts'
export { createAndroidAvatar } from './androidAvatar.ts'
export type {
    AndroidVoiceEmitter,
    AndroidVoiceEvent,
    AndroidVoiceNative,
    AndroidVoiceNativeModule,
    AndroidVoiceSnapshot,
} from './androidVoice.ts'
