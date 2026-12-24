// A person's recent searches. The server keeps them, and the words travel only in request bodies.
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { ConversationProblem, recordOf, textField, uuidArg, uuidField } from './conversation.ts'
import { ApiError } from './http.ts'
import { searchWords } from './search.ts'

export const recentSearchActions = ['recentSearches', 'recordSearch', 'removeRecentSearch', 'clearRecentSearches'] as const
export type RecentSearch = { id: string; query: string }
/** The search shows this many until a person asks for all of them. */
export const recentShown = 8
/** More than a space may keep. The server lowers it to what it keeps. */
const everyRecent = 1000

export async function handleRecentSearches(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/searches/recent`
    if (action === 'recentSearches') {
        // One more than shows, to know whether there are more.
        const limit = args.all ? everyRecent : recentShown + 1
        return readRecent(await call(http, 'GET', `${path}?limit=${limit}`))
    }
    if (action === 'recordSearch') return readOne(await call(http, 'POST', path, { query: searchWords(args.query) }))
    if (action === 'removeRecentSearch') {
        await call(http, 'DELETE', `${path}/${uuidArg(args.id, 'Choose a search first.')}`)
        return
    }
    if (action === 'clearRecentSearches') {
        await call(http, 'DELETE', path)
        return
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function readRecent(value: unknown) {
    if (!Array.isArray(value)) throw new ConversationProblem('The server’s recent searches could not be read.')
    return value.map(readOne)
}

function readOne(value: unknown): RecentSearch {
    const record = recordOf(value, 'recent searches')
    return { id: uuidField(record, 'id'), query: textField(record, 'query') }
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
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
