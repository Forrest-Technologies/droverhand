// Browser MediaRecorder capture for chat.dictation (TranscribeRecording).
//
// Nothing opens until start() is called. Audio stays in memory: nothing here persists, logs, or
// sends it. A session reset discards an unfinished recording. The caller decides whether to
// transcribe a finished one, and must drop a clip it already holds when the session resets, so
// words are never sent to a space other than the one they were spoken in.

import type { PageLifecycleTarget } from './browserCallRuntime.ts'
import {
    classifyMediaError,
    defaultGetUserMedia,
    stopTracks,
    type BrowserAudioHost,
    type BrowserMediaStream,
} from './call/browserAudio.ts'
import {
    microphoneRefusal,
    recordingBounds,
    recordingCancelled,
    recordingTooLarge,
    type Recorder as DictationRecorder,
    type Recording,
    type RecordingLimits,
    type RecordingSession,
} from './recording.ts'
import type { Session } from './session.ts'
import { recordingAudioTypes, SpeechProblem, type RecordingAudioType } from './speech.ts'

export { recordingDefaultMaxDurationMs, recordingMaxDurationMs } from './recording.ts'

/** How often the browser hands over audio, so the size bound holds while recording. */
const chunkMs = 1000

/** In order of preference. Each base type is one the transcription route takes. */
const preferredTypes = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/mp4',
    'audio/ogg;codecs=opus',
    'audio/ogg',
] as const

export type BrowserRecorderChunk = {
    readonly size: number
    arrayBuffer(): Promise<ArrayBuffer>
}

export type BrowserMediaRecorder = {
    readonly state: string
    readonly mimeType: string
    ondataavailable: ((event: { data: BrowserRecorderChunk }) => void) | null
    onerror: (() => void) | null
    onstop: (() => void) | null
    start(timeslice?: number): void
    stop(): void
}

export type BrowserMediaRecorderPort = {
    new (stream: BrowserMediaStream, options: { mimeType: string }): BrowserMediaRecorder
    isTypeSupported(type: string): boolean
}

export type BrowserRecorderHost = RecordingLimits & {
    getUserMedia?: BrowserAudioHost['getUserMedia']
    mediaRecorder?: BrowserMediaRecorderPort
    pageEvents?: PageLifecycleTarget
}

export type BrowserRecording = Recording
export type BrowserRecordingSession = RecordingSession
export type BrowserRecorder = DictationRecorder

/**
 * A session reset (sign-out, or another account or space) discards the recording, as does pagehide.
 * The recorder can be used again afterwards.
 */
export function createBrowserRecorder(
    session: Pick<Session, 'onReset'>,
    host: BrowserRecorderHost = {},
): BrowserRecorder {
    const getUserMedia = host.getUserMedia ?? defaultGetUserMedia()
    const Recorder =
        host.mediaRecorder ?? (globalThis as { MediaRecorder?: BrowserMediaRecorderPort }).MediaRecorder
    const pageEvents = host.pageEvents ?? defaultPageEvents()
    const { maxBytes, maxDurationMs } = recordingBounds(host)
    /** Discards the one recording that is starting, running, or being read. */
    let discard: (() => void) | null = null
    let disposed = false

    function supportedType(): string | null {
        if (!getUserMedia || !Recorder) return null
        return preferredTypes.find((type) => Recorder.isTypeSupported(type)) ?? null
    }

    function cancel() {
        discard?.()
    }

    function start(): Promise<BrowserRecordingSession> {
        if (disposed) return Promise.reject(new SpeechProblem('This recorder is closed.'))
        if (discard) return Promise.reject(new SpeechProblem('A recording is already in progress.'))
        const mimeType = supportedType()
        if (!mimeType || !getUserMedia || !Recorder) {
            return Promise.reject(new SpeechProblem('This browser cannot record audio.'))
        }

        let stream: BrowserMediaStream | null = null
        let recorder: BrowserMediaRecorder | null = null
        let timer: ReturnType<typeof setTimeout> | undefined
        let chunks: BrowserRecorderChunk[] = []
        let size = 0
        let stopping = false
        let limitReached = false
        let settled = false

        let resolveStarted!: (session: BrowserRecordingSession) => void
        let rejectStarted!: (error: Error) => void
        const started = new Promise<BrowserRecordingSession>((resolve, reject) => {
            resolveStarted = resolve
            rejectStarted = reject
        })
        let resolveDone!: (recording: BrowserRecording) => void
        let rejectDone!: (error: Error) => void
        const done = new Promise<BrowserRecording>((resolve, reject) => {
            resolveDone = resolve
            rejectDone = reject
        })
        // A cancelled recording nobody is waiting on is not an unhandled rejection.
        done.catch(() => {})

        const release = () => {
            clearTimeout(timer)
            if (recorder) {
                recorder.ondataavailable = null
                recorder.onerror = null
                recorder.onstop = null
                if (recorder.state !== 'inactive') {
                    try {
                        recorder.stop()
                    } catch {
                        // Stopping the tracks below releases the microphone either way.
                    }
                }
                recorder = null
            }
            if (stream) {
                stopTracks(stream)
                stream = null
            }
        }

        const finish = () => {
            settled = true
            release()
            chunks = []
            discard = null
            unsubscribe()
            pageEvents?.removeEventListener('pagehide', onPageHide)
        }

        const fail = (error: Error) => {
            if (settled) return
            finish()
            // Whichever the caller is waiting on hears it; rejecting a settled promise is a no-op.
            rejectStarted(error)
            rejectDone(error)
        }

        const abandon = () => fail(recordingCancelled())
        const onPageHide = () => abandon()

        const deliver = async (contentType: RecordingAudioType) => {
            // The microphone is let go of before the audio is read.
            release()
            try {
                const parts = await Promise.all(chunks.map((chunk) => chunk.arrayBuffer()))
                if (settled) return
                const audio = new Uint8Array(parts.reduce((sum, part) => sum + part.byteLength, 0))
                let offset = 0
                for (const part of parts) {
                    audio.set(new Uint8Array(part), offset)
                    offset += part.byteLength
                }
                if (audio.byteLength === 0) {
                    fail(new SpeechProblem('Nothing was recorded. Try again.'))
                } else {
                    finish()
                    resolveDone({ audio, contentType, limitReached })
                }
            } catch {
                fail(new SpeechProblem('The recording could not be read. Try again.'))
            }
        }

        const stop = () => {
            if (settled || stopping || !recorder) return done
            stopping = true
            clearTimeout(timer)
            try {
                recorder.stop()
            } catch {
                fail(new SpeechProblem('The recording failed. Try again.'))
            }
            return done
        }

        const record = (opened: BrowserMediaStream) => {
            stream = opened
            try {
                const created = new Recorder(opened, { mimeType })
                recorder = created
                let contentType: RecordingAudioType | null = null
                created.ondataavailable = ({ data }) => {
                    if (data.size === 0) return
                    size += data.size
                    if (size > maxBytes) fail(recordingTooLarge(maxBytes))
                    else chunks.push(data)
                }
                created.onerror = () => fail(new SpeechProblem('The recording failed. Try again.'))
                created.onstop = () => {
                    if (!stopping) fail(new SpeechProblem('The microphone stopped. Record again.'))
                    else if (contentType) void deliver(contentType)
                }
                created.start(chunkMs)
                contentType = contentTypeOf(created.mimeType || mimeType)
                if (!contentType) throw new Error('The recorder chose a type the server does not take.')
                timer = setTimeout(() => {
                    limitReached = true
                    void stop()
                }, maxDurationMs)
                resolveStarted({ done, stop })
            } catch {
                fail(new SpeechProblem('This browser could not start recording.'))
            }
        }

        discard = abandon
        const unsubscribe = session.onReset(abandon)
        pageEvents?.addEventListener('pagehide', onPageHide)

        const refused = (error: unknown) => fail(microphoneRefusal(classifyMediaError(error)))
        try {
            getUserMedia({
                audio: {
                    channelCount: 1,
                    echoCancellation: true,
                    noiseSuppression: true,
                    autoGainControl: true,
                },
            }).then((opened) => {
                // Permission granted after a cancel or reset: let the microphone go at once.
                if (settled) stopTracks(opened)
                else record(opened)
            }, refused)
        } catch (error) {
            refused(error)
        }
        return started
    }

    return {
        available: () => !disposed && supportedType() !== null,
        start,
        cancel,
        dispose() {
            disposed = true
            cancel()
        },
    }
}

function contentTypeOf(mimeType: string): RecordingAudioType | null {
    const base = mimeType.split(';', 1)[0]?.trim().toLowerCase()
    return recordingAudioTypes.find((type) => type === base) ?? null
}

function defaultPageEvents(): PageLifecycleTarget | undefined {
    const target = globalThis as unknown as Partial<PageLifecycleTarget>
    if (typeof target.addEventListener !== 'function' || typeof target.removeEventListener !== 'function') {
        return undefined
    }
    return target as PageLifecycleTarget
}
