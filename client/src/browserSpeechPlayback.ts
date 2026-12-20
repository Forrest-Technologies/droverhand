// Browser Web Audio playback for one read-aloud or live voice sample clip at a time.
// Runs under backend/drover/http.py's CSP: audio is played from memory, with no media element,
// blob: URL or data: URL. This module makes no request and stores nothing.

import { defaultAudioContext, pcm16ToFloat32 } from './call/browserAudio.ts'
import { limits } from './call/frames.ts'
import type { Session } from './session.ts'
import type { SpokenAudio } from './speech.ts'
import type { LiveVoiceSample } from './voiceSettings.ts'

const resumeTimeoutMs = 1_000

/** What `speakText` and `sampleLiveVoice` return. PCM is 16-bit mono at 24 kHz. */
export type SpeechClip = SpokenAudio | LiveVoiceSample

export type SpeechPlaybackEnd = 'ended' | 'stopped'

export type SpeechPlaybackRun = {
    /** Resolves when the clip ends or is stopped. Rejects when it cannot be loaded or played. */
    done: Promise<SpeechPlaybackEnd>
    /** Stops this run only. It never stops a later one. */
    stop(): void
}

export type SpeechPlayback = {
    /**
     * Call directly from a click or key press: audio is unlocked before this returns.
     * Stops whatever this page is already reading, then loads and plays one clip. Pass the
     * signal to the request so that stopping cancels it.
     */
    play(load: (signal: AbortSignal) => Promise<SpeechClip>): SpeechPlaybackRun
    /** Stops the run this playback started, loading or audible. */
    stop(): void
}

type SpeechAudioBuffer = { getChannelData(channel: number): Float32Array }

type SpeechAudioSource = {
    buffer: SpeechAudioBuffer | null
    onended: (() => void) | null
    connect(destination: unknown): void
    disconnect(): void
    start(): void
    stop(): void
}

export type SpeechAudioContext = {
    readonly state?: string
    readonly destination: unknown
    resume?(): Promise<void> | void
    close(): Promise<void> | void
    createBuffer(channels: number, length: number, sampleRate: number): SpeechAudioBuffer
    createBufferSource(): SpeechAudioSource
    decodeAudioData(
        data: ArrayBufferLike,
        resolve: (buffer: SpeechAudioBuffer) => void,
        reject: (error: unknown) => void,
    ): Promise<SpeechAudioBuffer> | void
}

export type SpeechPlaybackHost = {
    createAudioContext?: () => SpeechAudioContext
    pageEvents?: {
        addEventListener(type: 'pagehide', listener: () => void): void
        removeEventListener(type: 'pagehide', listener: () => void): void
    }
}

export class SpeechPlaybackProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'SpeechPlaybackProblem'
    }
}

// One run per page, across every playback instance, so two clips never sound together.
let stopCurrent: (() => void) | null = null

/** A session reset (sign-out, or another account or space) stops the audio, as does pagehide. */
export function createBrowserSpeechPlayback(
    session: Pick<Session, 'onReset'>,
    host: SpeechPlaybackHost = {},
): SpeechPlayback {
    let own: SpeechPlaybackRun | null = null
    return {
        play(load) {
            stopCurrent?.()
            own = startRun(session, host, load)
            return own
        },
        stop() {
            own?.stop()
        },
    }
}

function startRun(
    session: Pick<Session, 'onReset'>,
    host: SpeechPlaybackHost,
    load: (signal: AbortSignal) => Promise<SpeechClip>,
): SpeechPlaybackRun {
    const controller = new AbortController()
    const { signal } = controller
    let released = false
    const stop = () => {
        if (!released) controller.abort()
    }
    const pageEvents = host.pageEvents ?? defaultPageEvents()
    let context: SpeechAudioContext | null = null
    let source: SpeechAudioSource | null = null

    const unsubscribe = session.onReset(stop)
    pageEvents?.addEventListener('pagehide', stop)

    const release = () => {
        if (released) return
        released = true
        if (stopCurrent === stop) stopCurrent = null
        signal.removeEventListener('abort', release)
        unsubscribe()
        pageEvents?.removeEventListener('pagehide', stop)
        if (source) {
            source.onended = null
            quietly(() => source?.stop())
            quietly(() => source?.disconnect())
            source = null
        }
        if (context) {
            const closing = context
            context = null
            quietly(() => closing.close())
        }
    }
    // Runs inside abort(), so stop() silences the page before it returns.
    signal.addEventListener('abort', release, { once: true })

    const unlessStopped = <T>(work: Promise<T>): Promise<T> =>
        new Promise((resolve, reject) => {
            const onAbort = () => reject(new Error('stopped'))
            if (signal.aborted) onAbort()
            else signal.addEventListener('abort', onAbort, { once: true })
            work.then(
                (value) => (signal.aborted ? onAbort() : resolve(value)),
                reject,
            ).finally(() => signal.removeEventListener('abort', onAbort))
        })

    // Everything up to the first await runs in the caller's click or key press.
    const run = async (): Promise<SpeechPlaybackEnd> => {
        try {
            const audio = openContext(host)
            context = audio
            void resume(audio)
            const clip = await unlessStopped(load(signal))
            const buffer = await unlessStopped(bufferOf(audio, clip))
            await unlessStopped(ensureRunning(audio))
            // stop() can land between a step settling and this line running.
            if (signal.aborted) return 'stopped'
            const node = audio.createBufferSource()
            source = node
            node.buffer = buffer
            node.connect(audio.destination)
            await unlessStopped(
                new Promise<void>((resolve) => {
                    node.onended = () => resolve()
                    node.start()
                }),
            )
            return 'ended'
        } catch (error) {
            if (signal.aborted) return 'stopped'
            throw error
        } finally {
            release()
        }
    }

    stopCurrent = stop
    return { done: run(), stop }
}

function openContext(host: SpeechPlaybackHost): SpeechAudioContext {
    const create =
        host.createAudioContext ?? (defaultAudioContext() as (() => SpeechAudioContext) | undefined)
    try {
        if (create) return create()
    } catch {
        // Reported below in words a person can read.
    }
    throw new SpeechPlaybackProblem('This browser cannot play audio.')
}

async function bufferOf(context: SpeechAudioContext, clip: SpeechClip): Promise<SpeechAudioBuffer> {
    const unplayable = () => new SpeechPlaybackProblem('This audio could not be played.')
    try {
        if (clip.contentType === 'audio/pcm') {
            const { samples, remainder } = pcm16ToFloat32(clip.audio)
            if (samples.length === 0 || remainder !== null) throw unplayable()
            // The context resamples from 24 kHz to the device rate.
            const buffer = context.createBuffer(limits.channels, samples.length, limits.sampleRate)
            buffer.getChannelData(0).set(samples)
            return buffer
        }
        // decodeAudioData detaches what it is given, so the caller keeps its own bytes.
        const data = new Uint8Array(clip.audio).buffer
        return await new Promise<SpeechAudioBuffer>((resolve, reject) => {
            // Older engines only call back; newer ones also return a promise.
            context.decodeAudioData(data, resolve, reject)?.then(resolve, reject)
        })
    } catch {
        throw unplayable()
    }
}

function resume(context: SpeechAudioContext): Promise<void> {
    try {
        return Promise.resolve(context.resume?.()).catch(() => {})
    } catch {
        return Promise.resolve()
    }
}

/** A context the browser keeps suspended never ends its source, so refuse instead of hanging. */
async function ensureRunning(context: SpeechAudioContext): Promise<void> {
    if (context.state === undefined || context.state === 'running') return
    let timer: ReturnType<typeof setTimeout> | undefined
    await Promise.race([
        resume(context),
        new Promise<void>((resolve) => {
            timer = setTimeout(resolve, resumeTimeoutMs)
        }),
    ])
    clearTimeout(timer)
    // resume() changes the state, which TypeScript's narrowing above cannot see.
    if ((context.state as string) !== 'running') {
        throw new SpeechPlaybackProblem('The browser blocked audio. Try playing it again.')
    }
}

function quietly(work: () => Promise<void> | void) {
    try {
        void Promise.resolve(work()).catch(() => {})
    } catch {
        // Already stopped, disconnected or closed.
    }
}

function defaultPageEvents(): SpeechPlaybackHost['pageEvents'] {
    const target = globalThis as unknown as Partial<NonNullable<SpeechPlaybackHost['pageEvents']>>
    if (!target.addEventListener || !target.removeEventListener) return undefined
    return target as NonNullable<SpeechPlaybackHost['pageEvents']>
}
