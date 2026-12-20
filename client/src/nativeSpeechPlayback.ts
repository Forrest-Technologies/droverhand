// Apple and Android playback for one read-aloud or live voice sample at a time, over the same
// speaker ports a live call uses. It plays the call's format only: 16-bit little-endian mono PCM
// at 24,000 samples a second.
//
// The native queues are bounded or silently refuse large pieces, so a clip is written a piece at a
// time, never more than three seconds ahead of what has been heard. This module makes no request,
// opens no microphone and stores nothing.
//
// A device has one audio engine and a live call always wins it: a call stops playback before it
// builds its ports, and playback is refused until the call lets go.

import type {
    SpeechClip,
    SpeechPlayback,
    SpeechPlaybackEnd,
    SpeechPlaybackRun,
} from './browserSpeechPlayback.ts'
import { createAndroidSpeaker } from './call/androidPorts.ts'
import type { AndroidVoiceNative } from './call/androidVoice.ts'
import type { AppleMediaNative } from './call/appleMedia.ts'
import { createAppleSpeaker } from './call/appleSpeaker.ts'
import { limits } from './call/frames.ts'
import type { SpeakerPort } from './call/ports.ts'
import type { Session } from './session.ts'
import { SpeechProblem } from './speech.ts'

const bytesPerMs = (limits.sampleRate * limits.bytesPerSample * limits.channels) / 1000
const pieceBytes = 100 * bytesPerMs
// Apple counts a sample once it leaves the loudspeaker, up to two seconds after taking it from
// the queue. The lead must outlast that delay, or a slow output route would run dry.
const leadMs = 3_000
// Silence after the clip. A clip shorter than the device's buffer would otherwise never start,
// and the engine is closed only once the clip itself has been heard, not while its end drains.
const tailBytes = 500 * bytesPerMs
const tickMs = 50
const stallMs = 5_000

const inCall = 'A call is using the speaker. End it first.'
const inUse = 'The speaker or microphone is in use. Try again when it is free.'
const unplayable = 'This audio could not be played.'
const unsupported = 'This device cannot play this kind of audio.'
const interrupted = 'The audio was interrupted. Play it again.'

export type NativeSpeechPlaybackHost = {
    clock?: {
        every(milliseconds: number, tick: () => void): () => void
    }
}

type Speaker = SpeakerPort & { readonly interrupted: boolean }

type AudioEngine = {
    snapshot():
        | { microphoneOpen: boolean; speakerOpen: boolean }
        | Promise<{ microphoneOpen: boolean; speakerOpen: boolean }>
}

let calls = 0
// One run per device, across every playback instance, so two clips never sound together.
let stopCurrent: (() => void) | null = null
// Engine opens run one at a time. A stopped run closes what its open left behind before the
// next run, or a call, touches the engine.
let settling: Promise<unknown> = Promise.resolve()

/** Stops speech playback and waits for it to let go. Returns a release that is safe to repeat. */
export async function holdSpeakerForCall(): Promise<() => void> {
    calls += 1
    stopCurrent?.()
    await settling
    let held = true
    return () => {
        if (!held) return
        held = false
        calls -= 1
    }
}

/** A session reset (sign-out, or another account or space) stops the audio. */
export function createAppleSpeechPlayback(
    session: Pick<Session, 'onReset'>,
    media: AppleMediaNative,
    host: NativeSpeechPlaybackHost = {},
): SpeechPlayback {
    return createNativeSpeechPlayback(session, media, () => createAppleSpeaker(media, true), host)
}

export function createAndroidSpeechPlayback(
    session: Pick<Session, 'onReset'>,
    voice: AndroidVoiceNative,
    host: NativeSpeechPlaybackHost = {},
): SpeechPlayback {
    return createNativeSpeechPlayback(session, voice, () => createAndroidSpeaker(voice, true), host)
}

function createNativeSpeechPlayback(
    session: Pick<Session, 'onReset'>,
    engine: AudioEngine,
    createSpeaker: () => Speaker,
    host: NativeSpeechPlaybackHost,
): SpeechPlayback {
    const clock = host.clock ?? {
        every(milliseconds: number, tick: () => void) {
            const timer = setInterval(tick, milliseconds)
            return () => clearInterval(timer)
        },
    }
    let own: SpeechPlaybackRun | null = null

    function startRun(load: (signal: AbortSignal) => Promise<SpeechClip>): SpeechPlaybackRun {
        const controller = new AbortController()
        const { signal } = controller
        let speaker: Speaker | null = null
        let stopClock: (() => void) | null = null
        let released = false
        const stop = () => {
            if (!released) controller.abort()
        }
        const unsubscribe = session.onReset(stop)

        const release = () => {
            if (released) return
            released = true
            if (stopCurrent === stop) stopCurrent = null
            signal.removeEventListener('abort', release)
            unsubscribe()
            stopClock?.()
            const open = speaker
            speaker = null
            if (open) {
                quietly(() => open.flush())
                quietly(() => open.close())
            }
        }
        // Runs inside abort(), so stop() silences the device before it returns.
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

        const open = async (): Promise<void> => {
            if (signal.aborted) return
            const state = await engine.snapshot()
            if (signal.aborted) return
            // Someone else's open engine is never taken over or closed.
            if (state.speakerOpen || state.microphoneOpen) throw new SpeechProblem(inUse)
            const port = createSpeaker()
            try {
                await port.open()
            } catch {
                quietly(() => port.close())
                throw new SpeechProblem(unplayable)
            }
            if (signal.aborted) quietly(() => port.close())
            else speaker = port
        }

        const write = (port: Speaker, audio: Uint8Array): Promise<void> =>
            new Promise((resolve, reject) => {
                // The Apple clock keeps counting across clips, so only its increase counts.
                const startMs = port.playedMs()
                const clipMs = Math.floor(audio.byteLength / bytesPerMs)
                const totalBytes = audio.byteLength + tailBytes
                const silence = new Uint8Array(pieceBytes)
                let sent = 0
                let heardMs = 0
                let waitedMs = 0
                const fill = () => {
                    while (sent < totalBytes && sent + pieceBytes <= (heardMs + leadMs) * bytesPerMs) {
                        const piece =
                            sent < audio.byteLength
                                ? audio.subarray(sent, sent + pieceBytes)
                                : silence.subarray(0, totalBytes - sent)
                        port.enqueue(piece)
                        sent += piece.byteLength
                    }
                }
                const tick = () => {
                    try {
                        if (port.interrupted) return reject(new SpeechProblem(interrupted))
                        const played = port.playedMs() - startMs
                        if (played >= clipMs) return resolve()
                        if (played > heardMs) {
                            heardMs = played
                            waitedMs = 0
                            fill()
                        } else if ((waitedMs += tickMs) >= stallMs) {
                            reject(new SpeechProblem(unplayable))
                        }
                    } catch {
                        reject(new SpeechProblem(unplayable))
                    }
                }
                fill()
                stopClock = clock.every(tickMs, tick)
            })

        const run = async (): Promise<SpeechPlaybackEnd> => {
            try {
                if (calls > 0) throw new SpeechProblem(inCall)
                const audio = pcmOf(await unlessStopped(load(signal)))
                const opened = settling.then(open)
                settling = opened.catch(() => {})
                await unlessStopped(opened)
                // stop() can land between a step settling and this line running.
                if (!speaker) return 'stopped'
                await unlessStopped(write(speaker, audio))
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

    return {
        play(load) {
            stopCurrent?.()
            own = startRun(load)
            return own
        },
        stop() {
            own?.stop()
        },
    }
}

/** Encoded audio, and PCM in another shape, is refused before the engine is touched. */
function pcmOf(clip: SpeechClip): Uint8Array {
    if (clip.contentType !== 'audio/pcm') throw new SpeechProblem(unsupported)
    if (
        'sampleRateHz' in clip &&
        (clip.sampleRateHz !== limits.sampleRate ||
            clip.channels !== limits.channels ||
            clip.bitsPerSample !== limits.bytesPerSample * 8)
    ) {
        throw new SpeechProblem(unsupported)
    }
    if (clip.audio.byteLength === 0 || clip.audio.byteLength % limits.bytesPerSample !== 0) {
        throw new SpeechProblem(unplayable)
    }
    return clip.audio
}

function quietly(work: () => void) {
    try {
        work()
    } catch {
        // Already flushed or closed.
    }
}
