// Shared TypeScript transport for tools.phone:
// GetPhoneConnections, ConnectPhoneConnection, DisconnectPhoneConnection,
// ReplacePhoneConnectionKey, TestPhoneConnection, and SaveCellularVoice.
//
// Each action sends one request with no automatic retries. Phone provider API keys pass
// through into one request body; nothing here persists, logs, returns, or repeats a key
// or arbitrary server text on key writes.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ApiError } from './http.ts'
import {
    cellularVoiceBodyOf,
    connectPhoneConnectionBodyOf,
    phoneKindOf,
    readCellularVoiceOptions,
    readPhoneConnection,
    readPhoneConnectionsView,
    readPhoneConnectionTest,
    replacePhoneKeyBodyOf,
} from './phoneConnections.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const phoneConnectionActions = [
    'phoneConnections',
    'connectPhoneConnection',
    'disconnectPhoneConnection',
    'replacePhoneConnectionKey',
    'testPhoneConnection',
    'saveCellularVoice',
] as const

export type PhoneConnectionAction = (typeof phoneConnectionActions)[number]

/** The mutating and testing actions. Only owners and admins of the space may use them. */
export const phoneConnectionWrites = [
    'connectPhoneConnection',
    'disconnectPhoneConnection',
    'replacePhoneConnectionKey',
    'testPhoneConnection',
    'saveCellularVoice',
] as const

const networkFailure = 'Couldn’t connect. Try again.'

const knownPhoneKeyBadRequests = new Set<string>([
    'The operator of this server has not allowed phone calls.',
    'Paste the key without spaces or line breaks.',
])

const knownTransportErrors = new Set<string>([
    'The request ran out of time.',
    'The server redirected the request.',
])

export async function handlePhoneConnections(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
    if (action === 'phoneConnections') {
        return readPhoneConnectionsView(await call(http, action, 'GET', phonePath(http, '')))
    }
    if (action === 'connectPhoneConnection') {
        const body = connectPhoneConnectionBodyOf(args)
        return readPhoneConnection(await call(http, action, 'POST', phonePath(http, ''), body))
    }
    if (action === 'disconnectPhoneConnection') {
        const kind = phoneKindOf(args)
        await call(http, action, 'DELETE', phonePath(http, `/${encodeURIComponent(kind)}`))
        return undefined
    }
    if (action === 'replacePhoneConnectionKey') {
        const kind = phoneKindOf(args)
        const body = replacePhoneKeyBodyOf(args)
        return readPhoneConnection(
            await call(http, action, 'POST', phonePath(http, `/${encodeURIComponent(kind)}/key`), body),
        )
    }
    if (action === 'testPhoneConnection') {
        const kind = phoneKindOf(args)
        return readPhoneConnectionTest(
            await call(http, action, 'POST', phonePath(http, `/${encodeURIComponent(kind)}/test`)),
        )
    }
    if (action === 'saveCellularVoice') {
        const body = cellularVoiceBodyOf(args)
        return readCellularVoiceOptions(
            await call(http, action, 'PUT', spacePath(http, '/voice/cellular'), body),
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(
    http: ScopedHttp,
    action: PhoneConnectionAction,
    method: string,
    path: string,
    body?: unknown,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action)
    }
}

function safely(error: unknown, action: PhoneConnectionAction): unknown {
    const status = error instanceof ApiError ? error.status : 0
    // Never pass through arbitrary server, proxy, or provider text on key writes, even for a partial echo.
    if (action === 'connectPhoneConnection' || action === 'replacePhoneConnectionKey') {
        if (status === 401) return new ApiError(401, 'Sign in before continuing.')
        if (status === 403) return new ApiError(403, forbiddenMessage(action))
        if (status === 404) return new ApiError(404, notFoundMessage(action))
        if (status === 409) {
            return new ApiError(
                409,
                action === 'replacePhoneConnectionKey'
                    ? 'That phone connection changed while updating the key. Reload and try again.'
                    : 'That phone provider is already connected in this space.',
            )
        }
        if (status === 503) return new ApiError(503, 'The server cannot store phone keys right now.')
        if (error instanceof ApiError && status === 400 && knownPhoneKeyBadRequests.has(error.message)) {
            return new ApiError(400, error.message)
        }
        if (error instanceof ApiError && status === 0 && knownTransportErrors.has(error.message)) {
            return new ApiError(0, error.message)
        }
        if (error instanceof TypeError || (error instanceof Error && error.message === networkFailure)) {
            return new ApiError(0, networkFailure)
        }
        return new ApiError(status, 'The server refused the request.')
    }
    if (!(error instanceof Error)) return error
    if (error instanceof TypeError) return new ApiError(0, networkFailure)
    if (status === 403 && isGenericRefusal(403, error.message)) {
        return new ApiError(403, forbiddenMessage(action))
    }
    if (status === 404 && isGenericRefusal(404, error.message)) {
        return new ApiError(404, notFoundMessage(action))
    }
    return error
}

function isGenericRefusal(status: number, message: string): boolean {
    const trimmed = message.trim()
    return (
        !trimmed ||
        trimmed === 'Forbidden' ||
        trimmed === 'Not Found' ||
        trimmed === `The server refused the request (${status}).`
    )
}

function forbiddenMessage(action: PhoneConnectionAction): string {
    if (action === 'phoneConnections') return 'You cannot view phone connections in this space.'
    if (action === 'saveCellularVoice') {
        return 'Only owners and admins of this space can change cellular voice settings.'
    }
    return 'Only owners and admins of this space can manage phone connections.'
}

function notFoundMessage(action: PhoneConnectionAction): string {
    if (
        action === 'disconnectPhoneConnection' ||
        action === 'replacePhoneConnectionKey' ||
        action === 'testPhoneConnection'
    ) {
        return 'That phone connection or space is no longer available.'
    }
    return 'That space is no longer available.'
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}

function phonePath(http: ScopedHttp, rest: string): string {
    return spacePath(http, `/phone-connections${rest}`)
}
