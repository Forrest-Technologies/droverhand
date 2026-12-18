import { ApiError } from './http.ts'
import type { DefinitionLocks } from './botDefinition.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    connectionIdOf,
    locksFromDefaults,
    newBotId,
    readApprovals,
    readCatalog,
    readConnections,
} from './botEditor.ts'

export const botEditorActions = ['connections', 'approvals', 'catalog', 'newBot'] as const

export async function loadSpaceLocks(http: ScopedHttp): Promise<DefinitionLocks | undefined> {
    try {
        return locksFromDefaults(await call(http, 'GET', spacePath(http, '/bot-defaults')))
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError) return undefined
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return undefined
        throw error
    }
}

export async function handleBotEditor(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'newBot') return newBotId()
    if (action === 'connections') return readConnections(await call(http, 'GET', spacePath(http, '/model-connections')))
    if (action === 'approvals') return readApprovals(await call(http, 'GET', spacePath(http, '/approvals')))
    if (action === 'catalog') {
        const connection = connectionIdOf(args)
        return readCatalog(await call(http, 'GET', spacePath(http, `/model-connections/${encodeURIComponent(connection)}/models`)))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
