// The contract every chat.dictation recorder keeps, whatever captures the sound.

import { ApiError } from './http.ts'
import {
    SpeechProblem,
    transcribeRecordingDefaultMaxBytes,
    transcribeRecordingMaxBytes,
    type RecordingAudioType,
} from './speech.ts'

export const recordingDefaultMaxDurationMs = 5 * 60 * 1000
export const recordingMaxDurationMs = 10 * 60 * 1000

export type RecordingLimits = {
    /** Narrow this to the server's maxRecordingBytes voice limit when it is known. */
    maxBytes?: number
    maxDurationMs?: number
}

/** Ready to pass to the transcribeRecording action. */
export type Recording = {
    audio: Uint8Array
    contentType: RecordingAudioType
    /** The time bound ended the recording, not the person. */
    limitReached: boolean
}

export type RecordingSession = {
    /**
     * Settles once: with the audio after stop() or at the time bound, or with the reason there is
     * none (an AbortError when it was cancelled or the session reset).
     */
    readonly done: Promise<Recording>
    stop(): Promise<Recording>
}

export type Recorder = {
    /** Whether this host can record. Never prompts. */
    available(): boolean
    /** Prompts for the microphone if needed and resolves once audio is being recorded. */
    start(): Promise<RecordingSession>
    /** Discards a starting or running recording. Safe to call at any time. */
    cancel(): void
    /** Cancels and refuses every later start. */
    dispose(): void
}

export function recordingBounds(limits: RecordingLimits): Required<RecordingLimits> {
    return {
        maxBytes: boundOf(limits.maxBytes, transcribeRecordingDefaultMaxBytes, transcribeRecordingMaxBytes),
        maxDurationMs: boundOf(limits.maxDurationMs, recordingDefaultMaxDurationMs, recordingMaxDurationMs),
    }
}

export function recordingTooLarge(maxBytes: number): ApiError {
    return new ApiError(413, `A recording may be at most ${maxBytes} bytes.`)
}

export function recordingCancelled(): Error {
    const error = new Error('The recording was cancelled.')
    error.name = 'AbortError'
    return error
}

export function microphoneRefusal(kind: string): SpeechProblem {
    if (kind === 'permission') return new SpeechProblem('Allow the microphone to record.')
    if (kind === 'missing') return new SpeechProblem('No microphone was found.')
    return new SpeechProblem('The microphone could not be opened.')
}

function boundOf(value: number | undefined, fallback: number, ceiling: number): number {
    if (value === undefined) return fallback
    if (!Number.isSafeInteger(value) || value <= 0) {
        throw new SpeechProblem('The recording limit could not be read.')
    }
    return Math.min(value, ceiling)
}
