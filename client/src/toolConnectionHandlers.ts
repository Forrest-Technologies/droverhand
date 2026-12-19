import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    connectionIdOf,
    readListedConnectionTools,
    readToolConnections,
} from './toolConnections.ts'

export const toolConnectionActions = ['toolConnections', 'connectionTools'] as const

export async function handleToolConnections(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'toolConnections') {
        return readToolConnections(await call(http, 'GET', spacePath(http, '/tool-connections')))
    }
    if (action === 'connectionTools') {
        const connection = connectionIdOf(args)
        return readListedConnectionTools(
            await call(http, 'GET', spacePath(http, `/tool-connections/${encodeURIComponent(connection)}/tools`)),
        )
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
