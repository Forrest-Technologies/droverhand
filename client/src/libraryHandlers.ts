import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readLibraryPage, readVersions } from './library.ts'

export const libraryActions = ['fileLibrary', 'fileVersions'] as const

export async function handleLibrary(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'fileLibrary') {
        const query = new URLSearchParams()
        if (typeof args.bot === 'string' && args.bot) query.set('bot', args.bot)
        if (args.source === 'bot' || args.source === 'person') query.set('source', args.source)
        if (typeof args.q === 'string' && args.q.trim()) query.set('q', args.q.trim())
        if (typeof args.after === 'string' && args.after) query.set('after', args.after)
        if (typeof args.limit === 'number') query.set('limit', String(args.limit))
        const suffix = query.size ? `?${query}` : ''
        return readLibraryPage(await call(http, 'GET', spacePath(http, `/files${suffix}`)))
    }
    if (action === 'fileVersions') {
        const file = typeof args.file === 'string' ? args.file : ''
        return readVersions(await call(http, 'GET', spacePath(http, `/files/${encodeURIComponent(file)}/versions`)))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, method: string, path: string): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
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

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId!)}${rest}`
}
