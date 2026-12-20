// Each action sends one request. Nothing here retries: a repeated secret could be typed
// twice, and a repeated takeover writes a second audit row.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ApiError } from './http.ts'
import { callIdOf, readRunSummary } from './runDetail.ts'
import { botIdOf, handBackOf, readSecretCard, secretEntryOf } from './waitingResponses.ts'

export const waitingResponseActions = ['secretCard', 'sendSecret', 'takeOver', 'handBack'] as const

/** These change what a run is waiting on, so a stale form must not switch spaces to send them. */
export const waitingResponseWrites = ['sendSecret', 'takeOver', 'handBack'] as const

export async function handleWaitingResponse(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
) {
    if (action === 'secretCard') {
        const path = secretPath(http, botIdOf(args), '/card')
        const toolCallId = callIdOf(args)
        return readSecretCard(await call(http, path, { toolCallId }), toolCallId)
    }
    if (action === 'sendSecret') {
        const path = secretPath(http, botIdOf(args))
        const toolCallId = callIdOf(args)
        await sendSecret(http, path, { toolCallId, ...secretEntryOf(args) })
        return undefined
    }
    if (action === 'takeOver') {
        return readRunSummary(await call(http, toolCallPath(http, callIdOf(args), '/takeover')))
    }
    if (action === 'handBack') {
        const path = toolCallPath(http, callIdOf(args), '/handback')
        return readRunSummary(await call(http, path, handBackOf(args)))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request('POST', path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

// Nothing from a failed send is passed on. A server, proxy, or host fetch could repeat the
// request body in its message, so every failure becomes one of these sentences.
async function sendSecret(http: ScopedHttp, path: string, body: unknown): Promise<void> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    let status: number
    try {
        status = (await http.request('POST', path, body)).status
    } catch (error) {
        status = error instanceof ApiError ? error.status : 0
    }
    if (status !== 204) throw new ApiError(status, secretFailure(status))
}

function secretFailure(status: number): string {
    if (status === 400) return 'The value or the point was refused. Check them before sending again.'
    if (status === 401) return 'Sign in again before answering this request.'
    if (status === 403) return 'You cannot answer this secret request.'
    if (status === 404) return 'This secret request is not here.'
    if (status === 409) return 'This request is no longer waiting, or its screen is not available.'
    if (status === 429) return 'Too many requests. Wait before sending again.'
    return 'It is not known whether the value was sent. Check the request before sending it again.'
}

function secretPath(http: ScopedHttp, botId: string, rest = ''): string {
    return spacePath(http, `/bots/${encodeURIComponent(botId)}/sandbox/secret-input${rest}`)
}

function toolCallPath(http: ScopedHttp, callId: string, rest: string): string {
    return spacePath(http, `/tool-calls/${encodeURIComponent(callId)}${rest}`)
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
