import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf, readExchanges } from './exchanges.ts'

export const exchangeActions = ['exchanges'] as const

export async function handleExchanges(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'exchanges') {
        const botId = botIdOf(args)
        const query = new URLSearchParams()
        if (typeof args.after === 'string' && args.after) query.set('after', args.after)
        if (typeof args.limit === 'number') query.set('limit', String(args.limit))
        const suffix = query.size ? `?${query}` : ''
        return readExchanges(await call(http, 'GET', botPath(http, botId, `/files${suffix}`)))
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

function botPath(http: ScopedHttp, botId: string, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}${rest}`
}
