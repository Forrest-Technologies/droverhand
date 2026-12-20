// Shared TypeScript transport for chat.read-aloud (SpeakText) and chat.dictation (TranscribeRecording).
//
// Audio bytes and transcripts stay in memory for one request: nothing here persists, caches,
// logs, or retries requests. Both actions enforce active-space scope, session-reset abort,
// caller AbortSignal cancellation, manual redirects, and strict request/response bounds.

import { sameScope, type AttachmentScope } from './attachmentBounds.ts'
import type { AttachmentFetchResponse, AttachmentGateway, UploadBody } from './attachmentHandlers.ts'
import { ApiError, isAbort } from './http.ts'
import { apiUrl } from './origin.ts'
import {
    decodeUtf8,
    readSpeechMediaType,
    readTranscriptBytes,
    speakRequestOf,
    speechProblemMaxBytes,
    SpeechProblem,
    transcribeRecordingOf,
    transcriptResponseMaxBytes,
    type PreparedSpeakRequest,
    type PreparedTranscribeRequest,
    type SpokenAudio,
    type TranscriptResult,
} from './speech.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const speechActions = [
    'speakText',
    'transcribeRecording',
] as const

export type SpeechAction = (typeof speechActions)[number]

const sessionChanged = 'The session changed. Try again.'
const oversizeAudio = 'The spoken audio is too large.'
const oversizeTranscript = 'The transcript response is too large.'
const unreadableAudio = 'The spoken audio could not be read.'
const unreadableTranscript = 'The server’s transcript could not be read.'
const speakAccept = 'audio/mpeg, audio/wav, audio/ogg, audio/pcm'

export async function handleSpeech(
    gateway: AttachmentGateway,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
    if (action === 'speakText') {
        const prepared = speakRequestOf(args)
        const signal = signalOf(args.signal)
        return speakText(gateway, prepared, signal)
    }
    if (action === 'transcribeRecording') {
        const prepared = transcribeRecordingOf(args)
        const signal = signalOf(args.signal)
        return transcribeRecording(gateway, prepared, signal)
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function speakText(
    gateway: AttachmentGateway,
    prepared: PreparedSpeakRequest,
    callerSignal: AbortSignal | undefined,
): Promise<SpokenAudio> {
    return runSpeech(
        gateway,
        'speakText',
        '/voice/speak',
        {
            accept: speakAccept,
            contentType: 'application/json',
            body: prepared.json,
        },
        callerSignal,
        async (response, signal) => {
            if (response.status !== 200) throw new SpeechProblem(unreadableAudio)
            const media = readSpeechMediaType(response.headers.get('content-type'))
            const declared = contentLength(response.headers.get('content-length'))
            if (declared !== null && declared > prepared.maxBytes) {
                throw new ApiError(413, oversizeAudio)
            }
            const bytes = await readBoundedBytes(response, prepared.maxBytes, signal, oversizeAudio)
            if (bytes.byteLength > prepared.maxBytes) throw new ApiError(413, oversizeAudio)
            if (bytes.byteLength === 0) throw new SpeechProblem('The server returned no spoken audio.')
            if (media.format === 'pcm' && bytes.byteLength % 2 !== 0) {
                throw new SpeechProblem('The server returned invalid PCM audio.')
            }
            return {
                format: media.format,
                contentType: media.contentType,
                audio: bytes,
            }
        },
    )
}

async function transcribeRecording(
    gateway: AttachmentGateway,
    prepared: PreparedTranscribeRequest,
    callerSignal: AbortSignal | undefined,
): Promise<TranscriptResult> {
    return runSpeech(
        gateway,
        'transcribeRecording',
        '/voice/transcribe',
        {
            accept: 'application/json',
            contentType: prepared.contentType,
            body: bytesUploadBody(prepared.audio),
        },
        callerSignal,
        async (response, signal) => {
            if (response.status !== 200) throw new SpeechProblem(unreadableTranscript)
            if (mediaType(response.headers.get('content-type') ?? '') !== 'application/json') {
                throw new SpeechProblem(unreadableTranscript)
            }
            const declared = contentLength(response.headers.get('content-length'))
            if (declared !== null && declared > transcriptResponseMaxBytes) {
                throw new ApiError(413, oversizeTranscript)
            }
            const bytes = await readBoundedBytes(
                response,
                transcriptResponseMaxBytes,
                signal,
                oversizeTranscript,
            )
            return readTranscriptBytes(bytes)
        },
    )
}

async function runSpeech<T>(
    gateway: AttachmentGateway,
    action: SpeechAction,
    rest: '/voice/speak' | '/voice/transcribe',
    wire: {
        accept: string
        contentType: string
        body: string | UploadBody
    },
    callerSignal: AbortSignal | undefined,
    project: (response: AttachmentFetchResponse, signal: AbortSignal) => Promise<T>,
): Promise<T> {
    const scope = openScope(gateway)
    if (callerSignal?.aborted) throw cancelled(callerSignal, action)
    const timeoutMs = gateway.timeoutMs ?? 100_000
    const controller = new AbortController()
    let timedOut = false
    let scopeReset = false
    let completed = false
    const onReset = () => {
        scopeReset = true
        controller.abort()
    }
    const onCallerAbort = () => controller.abort(callerSignal?.reason)
    const unsubscribe = gateway.onReset(onReset)
    callerSignal?.addEventListener('abort', onCallerAbort, { once: true })
    const timer = setTimeout(() => {
        timedOut = true
        controller.abort()
    }, timeoutMs)
    try {
        ensureScope(gateway, scope)
        const auth = await observe(controller.signal, gateway.authorize(scope, 'POST'))
        ensureScope(gateway, scope)
        if (!auth) throw new ApiError(401, 'Sign in before continuing.')
        const headers = new Headers({
            Accept: wire.accept,
            'Content-Type': wire.contentType,
        })
        if (auth.bearer) {
            headers.set('Authorization', `Bearer ${auth.bearer}`)
        } else {
            if (!auth.antiforgery) throw new Error('DroverHand did not issue a request token.')
            headers.set('X-XSRF-TOKEN', auth.antiforgery)
            if (auth.cookie) headers.set('Cookie', auth.cookie)
        }
        const path = `/api/spaces/${encodeURIComponent(scope.spaceId)}${rest}`
        const response = await sendSpeech(
            gateway,
            scope.origin,
            path,
            headers,
            wire.body,
            auth.credentials,
            controller.signal,
        )
        ensureScope(gateway, scope)
        if (!response.ok) throw await refusedSpeech(response, action, controller.signal)
        const result = await project(response, controller.signal)
        ensureScope(gateway, scope)
        completed = true
        return result
    } catch (error) {
        if (scopeReset) throw new Error(sessionChanged)
        ensureScope(gateway, scope)
        if (timedOut) throw new ApiError(0, 'The request ran out of time.')
        if (callerSignal?.aborted) throw cancelled(callerSignal, action)
        if (isAbort(error)) throw new ApiError(0, 'The request ran out of time.')
        throw error
    } finally {
        clearTimeout(timer)
        unsubscribe()
        callerSignal?.removeEventListener('abort', onCallerAbort)
        // Drops an unread or refused body stream without leaving a reader open.
        if (!completed) controller.abort()
    }
}

async function sendSpeech(
    gateway: AttachmentGateway,
    origin: string,
    path: string,
    headers: Headers,
    body: string | UploadBody,
    credentials: 'include' | 'omit',
    signal: AbortSignal,
): Promise<AttachmentFetchResponse> {
    try {
        const response = await gateway.fetch(apiUrl(origin, path), {
            method: 'POST',
            headers,
            body,
            redirect: 'manual',
            credentials,
            signal,
        })
        if (
            response.type === 'opaqueredirect' ||
            response.status === 0 ||
            (response.status >= 300 && response.status < 400)
        ) {
            throw new ApiError(0, 'The server redirected the request.')
        }
        return response
    } catch (error) {
        if (isAbort(error) || error instanceof ApiError) throw error
        if (error instanceof TypeError) throw new ApiError(0, 'Couldn’t connect. Try again.')
        if (error instanceof Error) throw error
        throw new ApiError(0, 'Couldn’t connect. Try again.')
    }
}

async function readBoundedBytes(
    response: AttachmentFetchResponse,
    limit: number,
    signal: AbortSignal,
    oversizeMessage: string,
): Promise<Uint8Array> {
    try {
        return await response.bytes(limit, signal)
    } catch (error) {
        if (error instanceof Error && /larger than the limit/.test(error.message)) {
            throw new ApiError(413, oversizeMessage)
        }
        throw error
    }
}

async function refusedSpeech(
    response: AttachmentFetchResponse,
    action: SpeechAction,
    signal: AbortSignal,
): Promise<ApiError> {
    const status = response.status
    const type = response.headers.get('content-type') ?? ''
    const declared = contentLength(response.headers.get('content-length'))
    if (
        (type.includes('application/problem+json') || type.includes('application/json')) &&
        (declared === null || declared <= speechProblemMaxBytes)
    ) {
        try {
            const rawBytes = await response.bytes(speechProblemMaxBytes, signal)
            const rawText = decodeUtf8(rawBytes, () => new Error('invalid problem'))
            const parsed = JSON.parse(rawText) as unknown
            const record =
                parsed && typeof parsed === 'object' && !Array.isArray(parsed)
                    ? (parsed as Record<string, unknown>)
                    : {}
            const title = typeof record.title === 'string' && record.title ? record.title : null
            const reason = typeof record.refusal === 'string' ? record.refusal : undefined
            if (title) return new ApiError(status, title, reason)
        } catch (error) {
            if (signal.aborted) throw error
            // Fall through to the plain status refusal.
        }
    }
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 403) {
        return new ApiError(
            403,
            action === 'speakText'
                ? 'You cannot read replies aloud in this space.'
                : 'You cannot transcribe recordings in this space.',
        )
    }
    if (status === 404) {
        return new ApiError(
            404,
            action === 'speakText'
                ? 'That message, speech model, or space is no longer available.'
                : 'That space is no longer available.',
        )
    }
    if (status === 413) {
        return new ApiError(
            413,
            action === 'speakText'
                ? 'Text to read aloud is too long for this server.'
                : 'This recording is too large for this server.',
        )
    }
    return new ApiError(status, `The server refused the request (${status}).`)
}

function bytesUploadBody(bytes: Uint8Array): UploadBody {
    let sent = false
    return {
        length: bytes.byteLength,
        async next(signal: AbortSignal): Promise<Uint8Array | null> {
            if (signal.aborted) {
                const error = new Error('The transcription was cancelled.')
                error.name = 'AbortError'
                throw error
            }
            if (sent) return null
            sent = true
            return bytes
        },
    }
}

function openScope(gateway: AttachmentGateway): AttachmentScope {
    const scope = gateway.scope()
    if (!scope) throw new Error('Choose an account and a space first.')
    return scope
}

function ensureScope(gateway: AttachmentGateway, scope: AttachmentScope) {
    const current = gateway.scope()
    if (!current || !sameScope(current, scope)) throw new Error(sessionChanged)
}

function signalOf(value: unknown): AbortSignal | undefined {
    if (value === undefined) return undefined
    if (
        typeof value !== 'object' ||
        value === null ||
        typeof (value as AbortSignal).aborted !== 'boolean' ||
        typeof (value as AbortSignal).addEventListener !== 'function'
    ) {
        throw new SpeechProblem('The cancel signal could not be read.')
    }
    return value as AbortSignal
}

function cancelled(signal: AbortSignal, action: SpeechAction): Error {
    if (signal.reason instanceof Error && signal.reason.name === 'AbortError') return signal.reason
    const error = new Error(
        action === 'speakText' ? 'Reading aloud was cancelled.' : 'Transcription was cancelled.',
    )
    error.name = 'AbortError'
    return error
}

function observe<T>(signal: AbortSignal, work: Promise<T>): Promise<T> {
    if (signal.aborted) {
        work.catch(() => {})
        return Promise.reject(abortError())
    }
    return new Promise((resolve, reject) => {
        const onAbort = () => reject(abortError())
        signal.addEventListener('abort', onAbort, { once: true })
        work.then(resolve, reject).finally(() => signal.removeEventListener('abort', onAbort))
    })
}

function abortError(): Error {
    const error = new Error('The request was cancelled.')
    error.name = 'AbortError'
    return error
}

function mediaType(value: string): string {
    return value.split(';', 1)[0]?.trim().toLowerCase() || ''
}

function contentLength(value: string | null): number | null {
    if (!value) return null
    const trimmed = value.trim()
    if (!/^(0|[1-9]\d*)$/.test(trimmed)) return null
    const parsed = Number(trimmed)
    return Number.isSafeInteger(parsed) ? parsed : Number.POSITIVE_INFINITY
}
