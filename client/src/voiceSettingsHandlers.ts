// Shared TypeScript transport for space.voice-avatars:
// SaveVoiceSettings, SampleLiveVoice, GetSimliSettings, SaveSimliKey, DeleteSimliKey,
// GetTalkingAvatarSettings, SaveTalkingAvatarKey, DeleteTalkingAvatarKey.
//
// An avatar API key passes through here into one request body. Nothing in this module keeps it,
// persists it, logs it, returns it, or repeats it in an error. No write or sample call is retried.

import { sameScope, type AttachmentScope } from './attachmentBounds.ts'
import type { AttachmentFetchResponse, AttachmentGateway } from './attachmentHandlers.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import type { VoiceChoice } from './botDefinition.ts'
import { ApiError, isAbort } from './http.ts'
import { apiUrl } from './origin.ts'
import {
    avatarKeyOf,
    liveSampleBitsPerSample,
    liveSampleChannels,
    liveSampleChoiceOf,
    liveSampleMaxBytes,
    liveSampleRateHz,
    mergeVoiceSettings,
    previousAvatarSettingsOf,
    previousVoiceSettingsOf,
    providerLabel,
    readAvatarSettings,
    readSpaceVoiceOptions,
    StaleAvatarSettings,
    VoiceSettingsProblem,
    voiceSettingsEditsOf,
    type AvatarServiceProvider,
    type AvatarServiceSettings,
    type LiveVoiceSample,
} from './voiceSettings.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const voiceSettingsActions = [
    'saveVoiceSettings',
    'sampleLiveVoice',
    'simliSettings',
    'saveSimliKey',
    'deleteSimliKey',
    'talkingAvatarSettings',
    'saveTalkingAvatarKey',
    'deleteTalkingAvatarKey',
] as const

export type VoiceSettingsAction = (typeof voiceSettingsActions)[number]

/** The mutating actions. Only owners and admins of the space may use them. */
export const voiceSettingsWrites = [
    'saveVoiceSettings',
    'saveSimliKey',
    'deleteSimliKey',
    'saveTalkingAvatarKey',
    'deleteTalkingAvatarKey',
] as const

const sessionChanged = 'The session changed. Try again.'
const unreadableSample = 'The live voice sample could not be read.'
const oversizeSample = 'The live voice sample is too large.'

export async function handleVoiceSettings(
    http: ScopedHttp,
    gateway: AttachmentGateway,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
    if (action === 'saveVoiceSettings') {
        const edits = voiceSettingsEditsOf(args.edits)
        const previous = previousVoiceSettingsOf(args.previous)
        const fresh = readSpaceVoiceOptions(await call(http, action, 'GET', '/voice/options'))
        const body = mergeVoiceSettings(fresh, previous, edits)
        return readSpaceVoiceOptions(await call(http, action, 'PUT', '/voice/settings', body))
    }
    if (action === 'sampleLiveVoice') {
        const choice = liveSampleChoiceOf(args)
        const signal = signalOf(args.signal)
        return sampleLiveVoice(gateway, choice, signal)
    }
    if (action === 'simliSettings') {
        return readAvatarSettings(await call(http, action, 'GET', '/voice/simli'), 'simli')
    }
    if (action === 'saveSimliKey') {
        return saveAvatarKey(http, action, 'simli', '/voice/simli', args)
    }
    if (action === 'deleteSimliKey') {
        return deleteAvatarKey(http, action, 'simli', '/voice/simli', args)
    }
    if (action === 'talkingAvatarSettings') {
        return readAvatarSettings(await call(http, action, 'GET', '/voice/talking-avatar'), 'talkingAvatar')
    }
    if (action === 'saveTalkingAvatarKey') {
        return saveAvatarKey(http, action, 'talkingAvatar', '/voice/talking-avatar', args)
    }
    if (action === 'deleteTalkingAvatarKey') {
        return deleteAvatarKey(http, action, 'talkingAvatar', '/voice/talking-avatar', args)
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function saveAvatarKey(
    http: ScopedHttp,
    action: VoiceSettingsAction,
    provider: AvatarServiceProvider,
    baseRest: string,
    args: Record<string, unknown>,
): Promise<AvatarServiceSettings> {
    const apiKey = avatarKeyOf(args.apiKey, provider)
    const previous = previousAvatarSettingsOf(args.previous, provider)
    const secrets = secretCandidates(apiKey, args.apiKey)
    if (previous) {
        const current = readAvatarSettings(await call(http, action, 'GET', baseRest, undefined, secrets), provider)
        if (current.available !== previous.available || current.connected !== previous.connected) {
            throw new StaleAvatarSettings(provider, current)
        }
    }
    return readAvatarSettings(
        await call(http, action, 'PUT', `${baseRest}/key`, { apiKey }, secrets),
        provider,
    )
}

async function deleteAvatarKey(
    http: ScopedHttp,
    action: VoiceSettingsAction,
    provider: AvatarServiceProvider,
    baseRest: string,
    args: Record<string, unknown>,
): Promise<AvatarServiceSettings> {
    const previous = previousAvatarSettingsOf(args.previous, provider)
    if (previous) {
        const current = readAvatarSettings(await call(http, action, 'GET', baseRest), provider)
        if (current.available !== previous.available || current.connected !== previous.connected) {
            throw new StaleAvatarSettings(provider, current)
        }
    }
    return readAvatarSettings(await call(http, action, 'DELETE', `${baseRest}/key`), provider)
}

async function sampleLiveVoice(
    gateway: AttachmentGateway,
    choice: VoiceChoice | null,
    callerSignal: AbortSignal | undefined,
): Promise<LiveVoiceSample> {
    const scope = openScope(gateway)
    if (callerSignal?.aborted) throw cancelled(callerSignal)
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
        const auth = await gateway.authorize(scope, 'POST')
        ensureScope(gateway, scope)
        if (!auth) throw new ApiError(401, 'Sign in before continuing.')
        const headers = new Headers({ Accept: 'audio/pcm' })
        const body = choice === null ? undefined : JSON.stringify(choice)
        if (body !== undefined) headers.set('Content-Type', 'application/json')
        if (auth.bearer) {
            headers.set('Authorization', `Bearer ${auth.bearer}`)
        } else {
            if (!auth.antiforgery) throw new Error('DroverHand did not issue a request token.')
            headers.set('X-XSRF-TOKEN', auth.antiforgery)
            if (auth.cookie) headers.set('Cookie', auth.cookie)
        }
        const path = `/api/spaces/${encodeURIComponent(scope.spaceId)}/voice/live-sample`
        const response = await sendSample(gateway, scope.origin, path, headers, body, auth.credentials, controller.signal)
        ensureScope(gateway, scope)
        if (!response.ok) throw await refusedSample(response)
        if (response.status !== 200) throw new VoiceSettingsProblem(unreadableSample)
        if (mediaType(response.headers.get('content-type') ?? '') !== 'audio/pcm') {
            throw new VoiceSettingsProblem(unreadableSample)
        }
        const declared = contentLength(response.headers.get('content-length'))
        if (declared !== null && declared > liveSampleMaxBytes) {
            throw new ApiError(413, oversizeSample)
        }
        let bytes: Uint8Array
        try {
            bytes = await response.bytes(liveSampleMaxBytes, controller.signal)
        } catch (error) {
            if (error instanceof Error && /larger than the limit/.test(error.message)) {
                throw new ApiError(413, oversizeSample)
            }
            throw error
        }
        ensureScope(gateway, scope)
        if (bytes.byteLength > liveSampleMaxBytes) throw new ApiError(413, oversizeSample)
        if (bytes.byteLength === 0) throw new VoiceSettingsProblem('The live voice returned no sample audio.')
        if (bytes.byteLength % 2 !== 0) throw new VoiceSettingsProblem('The live voice returned invalid sample audio.')
        completed = true
        return {
            contentType: 'audio/pcm',
            sampleRateHz: liveSampleRateHz,
            channels: liveSampleChannels,
            bitsPerSample: liveSampleBitsPerSample,
            audio: bytes,
        }
    } catch (error) {
        if (scopeReset) throw new Error(sessionChanged)
        try {
            ensureScope(gateway, scope)
        } catch (changed) {
            throw changed
        }
        if (timedOut) throw new ApiError(0, 'The request ran out of time.')
        if (callerSignal?.aborted) throw cancelled(callerSignal)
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

async function sendSample(
    gateway: AttachmentGateway,
    origin: string,
    path: string,
    headers: Headers,
    body: string | undefined,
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

async function refusedSample(response: AttachmentFetchResponse): Promise<ApiError> {
    const status = response.status
    const type = response.headers.get('content-type') ?? ''
    if (type.includes('application/problem+json') || type.includes('application/json')) {
        try {
            const parsed = JSON.parse(await response.text()) as unknown
            const record = parsed && typeof parsed === 'object' && !Array.isArray(parsed)
                ? (parsed as Record<string, unknown>)
                : {}
            const title = typeof record.title === 'string' && record.title ? record.title : null
            const reason = typeof record.refusal === 'string' ? record.refusal : undefined
            if (title) return new ApiError(status, title, reason)
        } catch {
            // Fall through to the plain status refusal.
        }
    }
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 403) return new ApiError(403, 'You cannot sample live voice in this space.')
    if (status === 404) return new ApiError(404, 'That live voice model or space is no longer available.')
    return new ApiError(status, `The server refused the request (${status}).`)
}

async function call(
    http: ScopedHttp,
    action: VoiceSettingsAction,
    method: string,
    rest: string,
    body?: unknown,
    secrets: string[] = [],
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action, secrets)
    }
}

function safely(error: unknown, action: VoiceSettingsAction, secrets: string[]): unknown {
    if (!(error instanceof Error)) return error
    const status = error instanceof ApiError ? error.status : 0
    // A server, proxy or transport that repeats the request body must never reflect an API key.
    if (containsSecret(error, secrets)) {
        return new ApiError(status, 'The server refused the request.')
    }
    if (error instanceof TypeError) {
        return new ApiError(0, 'Couldn’t connect. Try again.')
    }
    if (status === 403) return new ApiError(403, forbiddenMessage(action))
    if (status === 404) return new ApiError(404, 'That space is no longer available.')
    if (status === 503 && secrets.length > 0) {
        return new ApiError(503, 'The server cannot store keys right now.')
    }
    return error
}

function forbiddenMessage(action: VoiceSettingsAction): string {
    if (action === 'saveVoiceSettings') return 'Only owners and admins of this space can change voice settings.'
    if (action === 'simliSettings' || action === 'saveSimliKey' || action === 'deleteSimliKey') {
        return `Only owners and admins of this space can manage ${providerLabel('simli')} settings.`
    }
    if (action === 'talkingAvatarSettings' || action === 'saveTalkingAvatarKey' || action === 'deleteTalkingAvatarKey') {
        return `Only owners and admins of this space can manage ${providerLabel('talkingAvatar')} settings.`
    }
    return 'You cannot change voice settings in this space.'
}

function secretCandidates(trimmed: string, raw: unknown): string[] {
    const values = [trimmed]
    if (typeof raw === 'string' && raw && raw !== trimmed) values.push(raw)
    return values
}

function containsSecret(error: Error, secrets: string[]): boolean {
    if (!secrets.length) return false
    const fragments: string[] = [error.message]
    if (error instanceof ApiError) {
        if (error.refusal) fragments.push(error.refusal)
        if (error.conflict !== undefined) {
            try {
                fragments.push(JSON.stringify(error.conflict))
            } catch {
                // Unserializable conflict cannot be inspected; fall back to refusing safely.
                return true
            }
        }
    }
    return secrets.some((secret) => fragments.some((text) => text.includes(secret)))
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
        throw new VoiceSettingsProblem('The cancel signal could not be read.')
    }
    return value as AbortSignal
}

function cancelled(signal: AbortSignal): Error {
    if (signal.reason instanceof Error && signal.reason.name === 'AbortError') return signal.reason
    const error = new Error('The live voice sample was cancelled.')
    error.name = 'AbortError'
    return error
}

function mediaType(value: string): string {
    return value.split(';', 1)[0]?.trim().toLowerCase() || ''
}

function contentLength(value: string | null): number | null {
    if (!value || !/^(0|[1-9]\d*)$/.test(value)) return null
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) ? parsed : null
}
