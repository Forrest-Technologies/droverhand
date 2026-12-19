import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { previousStyleOf, readReplyStyle, styleOf } from './accountStyle.ts'

export const replyStyleActions = ['replyStyle', 'setReplyStyle'] as const

export class StaleReplyStyle extends Error {
    constructor() {
        super('Your reply style changed somewhere else. Reload it before saving.')
        this.name = 'StaleReplyStyle'
    }
}

export async function handleReplyStyle(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'replyStyle') {
        return readReplyStyle(await call(http, 'GET', '/api/account/style'))
    }
    if (action === 'setReplyStyle') {
        const style = styleOf(args)
        const previous = previousStyleOf(args)
        const current = readReplyStyle(await call(http, 'GET', '/api/account/style'))
        if (previous !== undefined && previous !== current.style && style !== current.style) {
            throw new StaleReplyStyle()
        }
        if (style === current.style) return current
        await call(http, 'PUT', '/api/account/style', { text: style })
        return readReplyStyle(await call(http, 'GET', '/api/account/style'))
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
