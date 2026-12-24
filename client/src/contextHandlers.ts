import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readContext, readShortened } from './contextUse.ts'
import { threadIdOf } from './conversation.ts'
import { ApiError } from './http.ts'

export const contextActions = ['context', 'shortenContext'] as const
/** A long conversation is summarized in passes, and the server goes on for minutes before it answers. */
export const shortenWaitMs = 300_000

export async function handleContext(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/threads/${encodeURIComponent(threadIdOf(args))}/context`
    if (action === 'context') return readContext(await call(http, 'GET', path))
    if (action === 'shortenContext') return readShortened(await call(http, 'POST', path + '/shorten'))
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, method: string, path: string): Promise<unknown> {
    try {
        const result = await http.request(method, path)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}
