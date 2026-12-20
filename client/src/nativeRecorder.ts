// Apple and Android microphone capture for chat.dictation (TranscribeRecording), over the same
// microphone ports a live call uses. The samples stay in memory and come back as one WAV file.
//
// Nothing opens or prompts until start() is called. Nothing here persists, logs, or sends audio.
// A session reset discards an unfinished recording, as does a live call or a system interruption.
// The caller cancels when the app leaves the foreground, and must drop a clip it already holds
// when the session resets, so words are never sent to a space other than the one they were
// spoken in.

import { createAndroidMicrophone } from './call/androidPorts.ts'
import type { AndroidVoiceNative } from './call/androidVoice.ts'
import { createAppleMicrophone } from './call/appleMicrophone.ts'
import { readAvailability, type AppleMediaNative } from './call/appleMedia.ts'
import { holdAudioForDictation } from './call/audioHold.ts'
import { limits } from './call/frames.ts'
import type { CaptureAvailability, MicrophonePort } from './call/ports.ts'
import {
    microphoneRefusal,
    recordingBounds,
    recordingCancelled,
    recordingTooLarge,
    type Recorder,
    type Recording,
    type RecordingLimits,
    type RecordingSession,
} from './recording.ts'
import type { Session } from './session.ts'
import { SpeechProblem } from './speech.ts'

export type NativeRecorderHost = RecordingLimits & {
    /** False when the native audio module is missing. Nothing then prompts or opens. */
    available?: boolean
}

type AudioEngine = {
    snapshot():
        | { microphoneOpen: boolean; speakerOpen: boolean }
        | Promise<{ microphoneOpen: boolean; speakerOpen: boolean }>
    requestMicrophone(): Promise<string>
    subscribe?(listener: (event: { type: string; began?: boolean }) => void): () => void
}

const wavHeaderBytes = 44
const inUse = 'The microphone is in use. End the call or recording first.'

/** The native work of the last attempt. A new attempt waits, so a late close cannot reach it. */
let settling: Promise<void> = Promise.resolve()

export function createAppleRecorder(
    session: Pick<Session, 'onReset'>,
    media: AppleMediaNative,
    host: NativeRecorderHost = {},
): Recorder {
    return createNativeRecorder(session, media, host, {
        microphone: (availability) => createAppleMicrophone(media, availability),
        // Opening the Apple microphone opens the loudspeaker with it.
        closeOutput: () => media.closeSpeaker(),
    })
}

export function createAndroidRecorder(
    session: Pick<Session, 'onReset'>,
    voice: AndroidVoiceNative,
    host: NativeRecorderHost = {},
): Recorder {
    return createNativeRecorder(session, voice, host, {
        microphone: (availability) => createAndroidMicrophone(voice, availability),
        closeOutput: () => {},
    })
}

function createNativeRecorder(
    session: Pick<Session, 'onReset'>,
    native: AudioEngine,
    host: NativeRecorderHost,
    platform: {
        microphone(availability: CaptureAvailability): MicrophonePort
        closeOutput(): void
    },
): Recorder {
    const { maxBytes, maxDurationMs } = recordingBounds(host)
    /** Discards the one recording that is starting or running. */
    let discard: (() => void) | null = null
    let disposed = false

    const available = () => !disposed && host.available !== false

    function close(microphone: MicrophonePort) {
        platform.closeOutput()
        microphone.close()
    }

    function start(): Promise<RecordingSession> {
        if (disposed) return Promise.reject(new SpeechProblem('This recorder is closed.'))
        if (discard) return Promise.reject(new SpeechProblem('A recording is already in progress.'))
        if (!available()) return Promise.reject(new SpeechProblem('This device cannot record audio.'))

        const releaseHold = holdAudioForDictation(() =>
            fail(new SpeechProblem('A call started, so the recording was discarded.')),
        )
        if (!releaseHold) return Promise.reject(new SpeechProblem(inUse))

        let microphone: MicrophonePort | null = null
        let stopListening: (() => void) | undefined
        let timer: ReturnType<typeof setTimeout> | undefined
        let chunks: Uint8Array[] = []
        let size = 0
        let limitReached = false
        let settled = false

        let resolveStarted!: (session: RecordingSession) => void
        let rejectStarted!: (error: Error) => void
        const started = new Promise<RecordingSession>((resolve, reject) => {
            resolveStarted = resolve
            rejectStarted = reject
        })
        let resolveDone!: (recording: Recording) => void
        let rejectDone!: (error: Error) => void
        const done = new Promise<Recording>((resolve, reject) => {
            resolveDone = resolve
            rejectDone = reject
        })
        // A cancelled recording nobody is waiting on is not an unhandled rejection.
        done.catch(() => {})

        const finish = () => {
            settled = true
            clearTimeout(timer)
            stopListening?.()
            if (microphone) close(microphone)
            microphone = null
            chunks = []
            discard = null
            unsubscribe()
            releaseHold()
        }

        const fail = (error: Error) => {
            if (settled) return
            finish()
            // Whichever the caller is waiting on hears it; rejecting a settled promise is a no-op.
            rejectStarted(error)
            rejectDone(error)
        }

        const abandon = () => fail(recordingCancelled())

        const stop = () => {
            if (settled) return done
            if (size === 0) {
                fail(new SpeechProblem('Nothing was recorded. Try again.'))
                return done
            }
            const audio = wavOf(chunks, size)
            finish()
            resolveDone({ audio, contentType: 'audio/wav', limitReached })
            return done
        }

        const keep = (pcm: Uint8Array) => {
            if (settled) return
            if (wavHeaderBytes + size + pcm.byteLength > maxBytes) {
                fail(recordingTooLarge(maxBytes))
                return
            }
            chunks.push(pcm.slice())
            size += pcm.byteLength
        }

        /** Every await may outlast the recording, so each is followed by a settled check. */
        const open = async (previous: Promise<void>) => {
            await previous
            if (settled) return
            const engine = await native.snapshot()
            if (settled) return
            // Someone else's open engine is never taken over or closed.
            if (engine.microphoneOpen || engine.speakerOpen) throw new SpeechProblem(inUse)
            const availability = readAvailability(await native.requestMicrophone())
            if (settled) return
            if (availability !== 'ok') throw microphoneRefusal(availability)
            stopListening = native.subscribe?.((event) => {
                if (event.type === 'interruption' && event.began) {
                    fail(new SpeechProblem('The recording was interrupted. Record again.'))
                }
            })
            const opening = platform.microphone(availability)
            microphone = opening
            const refused = await opening.open(keep)
            // The microphone can open after it was cancelled and closed. Close it again.
            if (settled) return close(opening)
            if (refused) throw microphoneRefusal(refused)
            timer = setTimeout(() => {
                limitReached = true
                void stop()
            }, maxDurationMs)
            resolveStarted({ done, stop })
        }

        discard = abandon
        const unsubscribe = session.onReset(abandon)
        settling = open(settling).catch((error: unknown) => {
            fail(error instanceof SpeechProblem ? error : microphoneRefusal('failed'))
        })
        return started
    }

    function cancel() {
        discard?.()
    }

    return {
        available,
        start,
        cancel,
        dispose() {
            disposed = true
            cancel()
        },
    }
}

/** The call's own format: 16-bit little-endian samples, one channel, 24,000 a second. */
function wavOf(chunks: Uint8Array[], dataBytes: number): Uint8Array {
    const wav = new Uint8Array(wavHeaderBytes + dataBytes)
    const header = new DataView(wav.buffer)
    const tag = (offset: number, text: string) => {
        for (let index = 0; index < text.length; index += 1) wav[offset + index] = text.charCodeAt(index)
    }
    const frameBytes = limits.channels * limits.bytesPerSample
    tag(0, 'RIFF')
    header.setUint32(4, wav.byteLength - 8, true)
    tag(8, 'WAVE')
    tag(12, 'fmt ')
    header.setUint32(16, 16, true)
    header.setUint16(20, 1, true)
    header.setUint16(22, limits.channels, true)
    header.setUint32(24, limits.sampleRate, true)
    header.setUint32(28, limits.sampleRate * frameBytes, true)
    header.setUint16(32, frameBytes, true)
    header.setUint16(34, limits.bytesPerSample * 8, true)
    tag(36, 'data')
    header.setUint32(40, dataBytes, true)
    let offset = wavHeaderBytes
    for (const chunk of chunks) {
        wav.set(chunk, offset)
        offset += chunk.byteLength
    }
    return wav
}
