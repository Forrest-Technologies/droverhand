// Contract v1 speech transport types, validators, and response projectors for
// chat.read-aloud (SpeakText) and chat.dictation (TranscribeRecording).
//
// Spoken text, audio bytes, and transcripts pass through memory for a single request.
// Nothing here persists, caches, logs, or echoes user text or audio in errors.

import { ApiError } from './http.ts'

export const speechFormats = ['mp3', 'wav', 'opus', 'pcm'] as const
export type SpeechFormat = (typeof speechFormats)[number]

export type SpeechMediaType =
    | 'audio/mpeg'
    | 'audio/wav'
    | 'audio/ogg; codecs=opus'
    | 'audio/pcm'

/** Audio media types accepted by POST /api/spaces/{spaceId}/voice/transcribe in Python. */
export const recordingAudioTypes = [
    'audio/webm',
    'audio/wav',
    'audio/x-wav',
    'audio/wave',
    'audio/mp4',
    'audio/m4a',
    'audio/x-m4a',
    'audio/mpeg',
    'audio/mp3',
    'audio/ogg',
] as const

export type RecordingAudioType = (typeof recordingAudioTypes)[number]

/** Server JSON request body limit for POST /voice/speak (backend/drover/http.py). */
export const speakRequestMaxBytes = 64 * 1024

/** Server audio stream limit for POST /voice/speak (backend/drover/voice/service.py). */
export const speakAudioMaxBytes = 64 * 1024 * 1024

/** Default client recording cap matching the self-hosted MaxVoiceRecordingBytes default (25 MiB). */
export const transcribeRecordingDefaultMaxBytes = 25 * 1024 * 1024

/** Hard client upload cap matching attachmentMaxBytes (64 MiB). */
export const transcribeRecordingMaxBytes = 64 * 1024 * 1024

/** Bounded JSON response limit matching backend/drover/voice/providers.py (_MAX_JSON). */
export const transcriptResponseMaxBytes = 4 * 1024 * 1024

/** Maximum transcript text length matching backend/drover/voice/providers.py. */
export const transcriptMaxCharacters = 1_000_000

/** Maximum bytes read from an error response body before falling back to a status message. */
export const speechProblemMaxBytes = 64 * 1024

export type SpeakTextRequest = {
    messageId?: string
    text?: string
    voice?: string
    format?: SpeechFormat
    connectionId?: string
    model?: string
}

export type PreparedSpeakRequest = {
    body: SpeakTextRequest
    json: string
    maxBytes: number
}

export type SpokenAudio = {
    format: SpeechFormat
    contentType: SpeechMediaType
    audio: Uint8Array
}

export type PreparedTranscribeRequest = {
    audio: Uint8Array
    contentType: RecordingAudioType
}

export type TranscriptResult = {
    text: string
}

export class SpeechProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'SpeechProblem'
    }
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const modelLimit = 200
const voiceLimit = 200
const controlChar = /[\u0000-\u001f\u007f-\u009f]/
const secretField = /(key|secret|token|password|credential|authorization)/i
const formatSet = new Set<string>(speechFormats)
const recordingTypeSet = new Set<string>(recordingAudioTypes)

/**
 * Validates and normalizes SpeakText arguments into the strict v1 SpeakRequest JSON body.
 * Exactly one of messageId or text must be given; connectionId and model only apply to sample text.
 */
export function speakRequestOf(args: Record<string, unknown>): PreparedSpeakRequest {
    const hasMessage = args.messageId !== undefined && args.messageId !== null
    const hasText = args.text !== undefined && args.text !== null
    if (hasMessage === hasText) {
        throw new SpeechProblem('Give a message or text to read aloud, but not both.')
    }
    const hasConnection = args.connectionId !== undefined && args.connectionId !== null
    const hasModel = args.model !== undefined && args.model !== null
    if (hasMessage && (hasConnection || hasModel)) {
        throw new SpeechProblem('A model to try reads sample text, named with its connection.')
    }
    const maxCharacters = optionalPositiveInt(args.maxCharacters, 'The read-aloud character limit could not be read.')
    const requestedMaxBytes = optionalPositiveInt(args.maxBytes, 'The audio size limit could not be read.')
    const maxBytes = requestedMaxBytes === null ? speakAudioMaxBytes : Math.min(requestedMaxBytes, speakAudioMaxBytes)

    const body: SpeakTextRequest = {}
    if (hasMessage) {
        body.messageId = uuidOf(args.messageId, 'Choose a message to read aloud.')
    } else {
        const words = textOf(args.text)
        if (maxCharacters !== null && words.length > maxCharacters) {
            throw new ApiError(413, `Text to read aloud may be at most ${maxCharacters} characters.`)
        }
        body.text = words
    }

    const voice = voiceOf(args.voice)
    if (voice !== null) body.voice = voice

    const format = formatOf(args.format)
    if (format !== null) body.format = format

    if (hasConnection || hasModel) {
        if (!hasConnection || !hasModel) {
            throw new SpeechProblem('Name both the connection and model for a speech sample.')
        }
        body.connectionId = uuidOf(args.connectionId, 'Choose a model connection of this space.')
        body.model = modelOf(args.model)
    }

    const json = JSON.stringify(body)
    if (utf8ByteLength(json) > speakRequestMaxBytes) {
        throw new ApiError(413, 'Text to read aloud is too long for this server.')
    }
    return { body, json, maxBytes }
}

/**
 * Validates recording bytes and audio Content-Type for TranscribeRecording before sending.
 * Limits only narrow against the client upload bound (64 MiB).
 */
export function transcribeRecordingOf(args: Record<string, unknown>): PreparedTranscribeRequest {
    const contentType = recordingTypeOf(args.contentType)
    const requestedMaxBytes = optionalPositiveInt(args.maxBytes, 'The recording size limit could not be read.')
    const maxBytes =
        requestedMaxBytes === null
            ? transcribeRecordingDefaultMaxBytes
            : Math.min(requestedMaxBytes, transcribeRecordingMaxBytes)

    const audio = args.audio
    if (!(audio instanceof Uint8Array)) {
        throw new SpeechProblem('Send a recording to write down.')
    }
    if (audio.byteLength === 0) {
        throw new SpeechProblem('Send a recording to write down.')
    }
    if (audio.byteLength > maxBytes) {
        throw new ApiError(413, `A recording may be at most ${maxBytes} bytes.`)
    }
    return { audio, contentType }
}

/** Validates the server's audio Content-Type header for SpeakText and maps it to a canonical format. */
export function readSpeechMediaType(
    header: string | null,
): { format: SpeechFormat; contentType: SpeechMediaType } {
    if (!header || controlChar.test(header)) {
        throw new SpeechProblem('The spoken audio could not be read.')
    }
    const parts = header.split(';')
    const base = parts[0]?.trim().toLowerCase() ?? ''
    if (base === 'audio/mpeg') return { format: 'mp3', contentType: 'audio/mpeg' }
    if (base === 'audio/wav') return { format: 'wav', contentType: 'audio/wav' }
    if (base === 'audio/pcm') return { format: 'pcm', contentType: 'audio/pcm' }
    if (base === 'audio/ogg') {
        for (const parameter of parts.slice(1)) {
            const equals = parameter.indexOf('=')
            if (equals === -1) continue
            const name = parameter.slice(0, equals).trim().toLowerCase()
            if (name !== 'codecs') continue
            const value = stripQuotes(parameter.slice(equals + 1).trim()).toLowerCase()
            if (value !== 'opus') throw new SpeechProblem('The spoken audio could not be read.')
        }
        return { format: 'opus', contentType: 'audio/ogg; codecs=opus' }
    }
    throw new SpeechProblem('The spoken audio could not be read.')
}

/** Decodes and projects a bounded JSON transcript body from TranscribeRecording. */
export function readTranscriptBytes(bytes: Uint8Array): TranscriptResult {
    if (bytes.byteLength > transcriptResponseMaxBytes) {
        throw new ApiError(413, 'The transcript response is too large.')
    }
    const raw = decodeUtf8(bytes, () => unreadableTranscript())
    let parsed: unknown
    try {
        parsed = JSON.parse(raw) as unknown
    } catch {
        throw unreadableTranscript()
    }
    return readTranscriptResponse(parsed)
}

/** Projects a parsed TranscriptResponse object ({ text }) and rejects malformed or oversize values. */
export function readTranscriptResponse(value: unknown): TranscriptResult {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw unreadableTranscript()
    }
    const record = value as Record<string, unknown>
    if (Object.keys(record).some((name) => secretField.test(name))) {
        throw unreadableTranscript()
    }
    if (!Object.prototype.hasOwnProperty.call(record, 'text') || typeof record.text !== 'string') {
        throw unreadableTranscript()
    }
    if (record.text.length > transcriptMaxCharacters) {
        throw new ApiError(413, 'The transcript response is too large.')
    }
    if (hasLoneSurrogate(record.text)) {
        throw unreadableTranscript()
    }
    return { text: record.text }
}

/** Strict UTF-8 decoding with a pure-JS fallback when TextDecoder is absent. */
export function decodeUtf8(bytes: Uint8Array, onInvalid: () => Error): string {
    const ctor = (
        globalThis as {
            TextDecoder?: new (label?: string, options?: { fatal?: boolean }) => {
                decode(input?: Uint8Array): string
            }
        }
    ).TextDecoder
    if (ctor) {
        try {
            return new ctor('utf-8', { fatal: true }).decode(bytes)
        } catch {
            throw onInvalid()
        }
    }
    let out = ''
    for (let index = 0; index < bytes.byteLength; ) {
        const b0 = bytes[index++]!
        if (b0 < 0x80) {
            out += String.fromCharCode(b0)
            continue
        }
        if (b0 >= 0xc2 && b0 <= 0xdf) {
            if (index >= bytes.byteLength) throw onInvalid()
            const b1 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80) throw onInvalid()
            out += String.fromCharCode(((b0 & 0x1f) << 6) | (b1 & 0x3f))
            continue
        }
        if (b0 >= 0xe0 && b0 <= 0xef) {
            if (index + 1 >= bytes.byteLength) throw onInvalid()
            const b1 = bytes[index++]!
            const b2 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80 || (b2 & 0xc0) !== 0x80) throw onInvalid()
            const code = ((b0 & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f)
            if (code < 0x800 || (code >= 0xd800 && code <= 0xdfff)) throw onInvalid()
            out += String.fromCharCode(code)
            continue
        }
        if (b0 >= 0xf0 && b0 <= 0xf4) {
            if (index + 2 >= bytes.byteLength) throw onInvalid()
            const b1 = bytes[index++]!
            const b2 = bytes[index++]!
            const b3 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80 || (b2 & 0xc0) !== 0x80 || (b3 & 0xc0) !== 0x80) throw onInvalid()
            const code = ((b0 & 0x07) << 18) | ((b1 & 0x3f) << 12) | ((b2 & 0x3f) << 6) | (b3 & 0x3f)
            if (code < 0x10000 || code > 0x10ffff) throw onInvalid()
            const offset = code - 0x10000
            out += String.fromCharCode(0xd800 + (offset >> 10), 0xdc00 + (offset & 0x3ff))
            continue
        }
        throw onInvalid()
    }
    return out
}

function uuidOf(value: unknown, message: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new SpeechProblem(message)
    }
    return value.toLowerCase()
}

function textOf(value: unknown): string {
    if (typeof value !== 'string') throw new SpeechProblem('Give text to read aloud.')
    if (hasLoneSurrogate(value)) throw new SpeechProblem('The text contains invalid characters.')
    const trimmed = value.trim()
    if (!trimmed) throw new SpeechProblem('Give text to read aloud.')
    return trimmed
}

function modelOf(value: unknown): string {
    if (typeof value !== 'string') throw new SpeechProblem('Name the model.')
    const model = value.trim()
    if (!model || model.length > modelLimit || hasLoneSurrogate(model)) {
        throw new SpeechProblem('Name the model.')
    }
    return model
}

function voiceOf(value: unknown): string | null {
    if (value === undefined || value === null || value === '') return null
    if (typeof value !== 'string') throw new SpeechProblem('Name a valid voice.')
    if (value.length > voiceLimit || controlChar.test(value) || hasLoneSurrogate(value)) {
        throw new SpeechProblem('Name a valid voice.')
    }
    const voice = value.trim()
    return voice || null
}

function formatOf(value: unknown): SpeechFormat | null {
    if (value === undefined || value === null || value === '') return null
    if (typeof value !== 'string') throw new SpeechProblem('Choose mp3, wav, opus or pcm audio.')
    const normalized = value.trim().toLowerCase()
    if (!normalized) return null
    if (!formatSet.has(normalized)) throw new SpeechProblem('Choose mp3, wav, opus or pcm audio.')
    return normalized as SpeechFormat
}

function recordingTypeOf(value: unknown): RecordingAudioType {
    if (typeof value !== 'string' || controlChar.test(value)) {
        throw new SpeechProblem('Send the recording as WebM, WAV, MP4, MP3 or Ogg audio.')
    }
    const base = value.split(';', 1)[0]?.trim().toLowerCase() ?? ''
    if (!recordingTypeSet.has(base)) {
        throw new SpeechProblem('Send the recording as WebM, WAV, MP4, MP3 or Ogg audio.')
    }
    return base as RecordingAudioType
}

function optionalPositiveInt(value: unknown, message: string): number | null {
    if (value === undefined || value === null) return null
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
        throw new SpeechProblem(message)
    }
    return value
}

function stripQuotes(value: string): string {
    if (value.length >= 2 && value.startsWith('"') && value.endsWith('"')) {
        return value.slice(1, -1)
    }
    return value
}

function hasLoneSurrogate(value: string): boolean {
    for (let index = 0; index < value.length; index += 1) {
        const code = value.charCodeAt(index)
        if (code >= 0xd800 && code <= 0xdbff) {
            const next = value.charCodeAt(index + 1)
            if (!(next >= 0xdc00 && next <= 0xdfff)) return true
            index += 1
        } else if (code >= 0xdc00 && code <= 0xdfff) {
            return true
        }
    }
    return false
}

function utf8ByteLength(value: string): number {
    const ctor = (globalThis as { TextEncoder?: new () => { encode(input: string): Uint8Array } }).TextEncoder
    if (ctor) return new ctor().encode(value).byteLength
    let bytes = 0
    for (let index = 0; index < value.length; index += 1) {
        let code = value.charCodeAt(index)
        if (code >= 0xd800 && code <= 0xdbff && index + 1 < value.length) {
            const next = value.charCodeAt(index + 1)
            if (next >= 0xdc00 && next <= 0xdfff) {
                code = 0x10000 + ((code - 0xd800) << 10) + (next - 0xdc00)
                index += 1
            }
        }
        if (code < 0x80) bytes += 1
        else if (code < 0x800) bytes += 2
        else if (code < 0x10000) bytes += 3
        else bytes += 4
    }
    return bytes
}

function unreadableTranscript(): SpeechProblem {
    return new SpeechProblem('The server’s transcript could not be read.')
}
