// Shared TypeScript transport for computers.page:
// ListConnectors, CreateConnectorPairing, RemoveConnector, and SetConnectorBots.
//
// Each action sends one request with no automatic retries. The server limits every route to the
// signed-in member's own computers. A pairing code is returned to the caller and nowhere else, and
// no refusal repeats server text other than the sentences listed here.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ApiError } from './http.ts'
import {
    connectorBotsBodyOf,
    connectorIdOf,
    readConnectorComputer,
    readConnectorComputers,
    readConnectorPairing,
    requireConfirmed,
} from './connectors.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const connectorActions = [
    'connectors',
    'createConnectorPairing',
    'removeConnector',
    'setConnectorBots',
] as const

export type ConnectorAction = (typeof connectorActions)[number]

const knownRefusals = new Set<string>([
    'Local connectors are turned off on this server.',
    'You can pair at most 10 computers in a space. Remove one first.',
    'One of those bots is not in this space. Load the list again and choose.',
])

export async function handleConnectors(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
    if (action === 'connectors') {
        return readConnectorComputers(await call(http, action, 'GET', ''))
    }
    if (action === 'createConnectorPairing') {
        return readConnectorPairing(await call(http, action, 'POST', '/pairing'))
    }
    if (action === 'removeConnector') {
        const connector = connectorIdOf(args)
        requireConfirmed(args, 'Confirm removing this computer first.')
        await call(http, action, 'DELETE', `/${encodeURIComponent(connector)}`)
        return undefined
    }
    if (action === 'setConnectorBots') {
        const connector = connectorIdOf(args)
        const body = connectorBotsBodyOf(args)
        requireConfirmed(args, 'Confirm which bots can use this computer first.')
        const path = `/${encodeURIComponent(connector)}/bots`
        return readConnectorComputer(await call(http, action, 'PUT', path, body))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(
    http: ScopedHttp,
    action: ConnectorAction,
    method: string,
    rest: string,
    body?: unknown,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/connectors${rest}`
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

function safely(error: unknown, action: ConnectorAction): ApiError {
    const status = error instanceof ApiError ? error.status : 0
    if (error instanceof ApiError && status === 400 && knownRefusals.has(error.message)) {
        return new ApiError(400, error.message)
    }
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 403) return new ApiError(403, 'You cannot manage computers in this space.')
    if (status === 404) {
        const onOneComputer = action === 'removeConnector' || action === 'setConnectorBots'
        return new ApiError(
            404,
            onOneComputer ? 'That computer or space is no longer available.' : 'That space is no longer available.',
        )
    }
    // No answer, or a server failure: a write may have happened, and only a fresh list can say.
    if (status === 0 || status >= 500) return new ApiError(status, unanswered(action))
    return new ApiError(status, 'The server refused the request.')
}

function unanswered(action: ConnectorAction): string {
    if (action === 'connectors') return 'Couldn’t load your computers. Try again.'
    if (action === 'createConnectorPairing') return 'Couldn’t get a pairing code. Try again.'
    return 'Couldn’t confirm the change. Reload your computers before trying again.'
}
