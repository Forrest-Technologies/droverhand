import { SpeechPlaybackProblem, type SpeechPlayback } from './browserSpeechPlayback.ts'
import type { Request } from './client.ts'
import { ApiError, isAbort } from './http.ts'
import { recordingBounds, type Recorder, type RecordingSession } from './recording.ts'
import type { Session } from './session.ts'
import { SpeechProblem, type SpokenAudio, type TranscriptResult } from './speech.ts'
import type { VoiceChoice } from './botDefinition.ts'
import type { VoiceLimits } from './voiceOptions.ts'
import type { LiveVoiceSample } from './voiceSettings.ts'

export type SpeechHost = (session: Pick<Session, 'onReset'>) => {
    recorder: (maxBytes: number) => Recorder
    playback: SpeechPlayback
    platform: 'browser' | 'device'
}

type Clip = { messageId: string } | { sample: 'speak' | 'live'; choice: VoiceChoice | null }
type State =
    | { phase: 'idle'; error?: string }
    | { phase: 'call' | 'opening' | 'writing' }
    | { phase: 'recording'; started: number }
    | { phase: 'playing'; id: string }

export type SpeechControls = ReturnType<typeof createSpeechControls>

function speechLimit(error: unknown) {
    if (!(error instanceof ApiError)) return
    if (error.status === 402)
        return 'This speech connection has reached its quota. Check API billing or choose another connection.'
    if (error.status === 429) return 'The speech provider is limiting requests. Try again in a moment.'
}

export function appendTranscript(draft: string, words: string) {
    return draft + (draft && !/\s$/.test(draft) ? ' ' : '') + words.trim()
}

// Own the whole operation, including the gap between microphone release and upload.
// A late result must never edit a new draft or clear a newer operation's controls.
export function createSpeechControls(host: ReturnType<SpeechHost>) {
    const listeners = new Set<() => void>()
    let state: State = { phase: 'idle' }
    let cancel: (() => void) | undefined
    let recording: RecordingSession | undefined

    function show(next: State) {
        state = next
        for (const listener of listeners) listener()
    }

    function stop(error?: string) {
        const discard = cancel
        cancel = undefined
        recording = undefined
        discard?.()
        if (state.phase !== 'call') show({ phase: 'idle', error })
    }

    async function dictate(
        request: Request,
        limits: VoiceLimits,
        insert: (words: string, timedOut: boolean) => void,
    ) {
        if (state.phase !== 'idle' && state.phase !== 'playing') return
        stop()
        const abort = new AbortController()
        let recorder: Recorder | undefined
        let audio: Uint8Array | undefined
        const discard = () => {
            abort.abort()
            recorder?.dispose()
            audio?.fill(0)
        }
        cancel = discard
        show({ phase: 'opening' })
        let writing = false
        try {
            const { maxBytes } = recordingBounds({ maxBytes: limits.maxRecordingBytes })
            recorder = host.recorder(maxBytes)
            if (!recorder.available())
                return stop('Recording is unavailable here. Type your message instead.')
            const opened = await recorder.start()
            if (cancel !== discard) return
            recording = opened
            show({ phase: 'recording', started: Date.now() })
            const clip = await opened.done
            audio = clip.audio
            if (cancel !== discard) return
            recording = undefined
            writing = true
            show({ phase: 'writing' })
            const { text } = await request<TranscriptResult>('transcribeRecording', {
                audio,
                contentType: clip.contentType,
                maxBytes,
                signal: abort.signal,
            })
            if (cancel !== discard) return
            if (!text.trim()) return stop('No speech was detected. Record again.')
            insert(text, clip.limitReached)
            stop()
        } catch (error) {
            if (cancel !== discard) return
            if (isAbort(error)) return stop()
            const limit = speechLimit(error)
            if (limit) return stop(limit)
            if (error instanceof ApiError && error.status === 413) {
                const { maxBytes } = recordingBounds({ maxBytes: limits.maxRecordingBytes })
                return stop(`Record a shorter message, up to ${maxBytes.toLocaleString()} bytes.`)
            }
            if (error instanceof ApiError && error.status === 403)
                return stop('You don’t have access to dictation. Ask a space admin.')
            if (!writing && error instanceof SpeechProblem) {
                if (error.message === 'Allow the microphone to record.') {
                    return stop(
                        host.platform === 'browser'
                            ? 'Allow microphone access in site settings, then record again.'
                            : 'Allow microphone access in your device settings, then record again.',
                    )
                }
                if (error.message === 'No microphone was found.')
                    return stop('Connect a microphone and try again.')
                return stop(error.message)
            }
            stop(
                writing
                    ? 'Couldn’t transcribe the recording. Record again or type your message.'
                    : 'Couldn’t open the microphone. Check access and try again.',
            )
        } finally {
            audio?.fill(0)
        }
    }

    async function play(request: Request, clip: Clip, limits: VoiceLimits) {
        if (state.phase !== 'idle' && state.phase !== 'playing') return
        stop()
        const id = 'messageId' in clip ? clip.messageId : clip.sample
        const end = () => host.playback.stop()
        cancel = end
        show({ phase: 'playing', id })
        const maxCharacters = limits.maxReadAloudCharacters
        try {
            await host.playback.play((signal) => {
                if ('sample' in clip && clip.sample === 'live') {
                    return request<LiveVoiceSample>('sampleLiveVoice', { choice: clip.choice, signal })
                }
                const args = 'messageId' in clip ? clip : { ...clip.choice, text: 'This is how I sound.' }
                return request<SpokenAudio>('speakText', {
                    ...args,
                    format: host.platform === 'browser' ? 'mp3' : 'pcm',
                    maxCharacters,
                    signal,
                })
            }).done
            if (cancel === end) stop()
        } catch (error) {
            if (cancel !== end) return
            const limit = speechLimit(error)
            if (limit) return stop(limit)
            if (error instanceof ApiError && error.status === 502)
                return stop('The speech service couldn’t provide audio. Check the connection or try again later.')
            if (error instanceof ApiError && error.status === 413 && maxCharacters) {
                return stop(
                    `Choose a shorter passage. This server reads up to ${maxCharacters.toLocaleString()} characters.`,
                )
            }
            if (error instanceof ApiError && error.status === 403)
                return stop('You don’t have access to this audio. Ask a space admin.')
            if (error instanceof SpeechPlaybackProblem) {
                return stop(
                    error.message === 'This audio could not be played.'
                        ? 'This browser couldn’t play the audio. Try another speech model.'
                        : error.message,
                )
            }
            if (error instanceof SpeechProblem && error.message.includes('cannot play')) {
                return stop('This device needs PCM audio. Try another speech model.')
            }
            stop('Couldn’t play this audio. Check the voice settings and try again.')
        }
    }

    return {
        subscribe(listener: () => void) {
            listeners.add(listener)
            return () => {
                listeners.delete(listener)
            }
        },
        snapshot: () => state,
        stop,
        dictate,
        finish() {
            if (!recording) return
            show({ phase: 'writing' })
            void recording.stop()
            recording = undefined
        },
        play,
        call(active: boolean) {
            if (active) {
                stop()
                show({ phase: 'call' })
            } else if (state.phase === 'call') show({ phase: 'idle' })
        },
    }
}
