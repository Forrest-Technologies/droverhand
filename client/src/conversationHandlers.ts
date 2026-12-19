import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    messageIdOf,
    mineOnlyOf,
    reactionKeyOf,
    readReactions,
    readSearchResults,
    readSummary,
    readThread,
    removeReactionOf,
    searchCursorOf,
    searchQueryOf,
    threadIdOf,
} from './conversation.ts'

export const conversationActions = [
    'search',
    'summary',
    'clearContext',
    'restoreContext',
    'react',
    'reactions',
] as const

export async function handleConversation(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'search') {
        const body: Record<string, unknown> = {
            query: searchQueryOf(args),
            mineOnly: mineOnlyOf(args),
        }
        const before = searchCursorOf(args)
        if (before) body.before = before
        return readSearchResults(await call(http, 'POST', spacePath(http, '/threads/search'), body))
    }
    if (action === 'summary') {
        const threadId = threadIdOf(args)
        return readSummary(await call(http, 'GET', spacePath(http, `/threads/${encodeURIComponent(threadId)}/summary`)))
    }
    if (action === 'clearContext') {
        const threadId = threadIdOf(args)
        return readThread(await call(http, 'POST', spacePath(http, `/threads/${encodeURIComponent(threadId)}/context/clear`)))
    }
    if (action === 'restoreContext') {
        const threadId = threadIdOf(args)
        return readThread(await call(http, 'POST', spacePath(http, `/threads/${encodeURIComponent(threadId)}/context/restore`)))
    }
    if (action === 'reactions') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        return readReactions(
            await call(
                http,
                'GET',
                spacePath(http, `/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/reactions`),
            ),
        )
    }
    if (action === 'react') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        const key = reactionKeyOf(args)
        const method = removeReactionOf(args) ? 'DELETE' : 'PUT'
        return readReactions(
            await call(
                http,
                method,
                spacePath(
                    http,
                    `/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/reactions/${encodeURIComponent(key)}`,
                ),
            ),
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
