import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readAsk, readPage, readPages } from './pages.ts'

export const pageActions = ['pages', 'page', 'keepPage', 'refreshPage', 'askPage'] as const

export async function handlePages(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'pages') {
        const query = typeof args.q === 'string' && args.q.trim() ? `?q=${encodeURIComponent(args.q.trim())}` : ''
        return readPages(await call(http, 'GET', spacePath(http, `/pages${query}`)))
    }
    const page = typeof args.page === 'string' ? args.page : ''
    if (action === 'page') {
        const version = typeof args.version === 'number' ? `?version=${args.version}` : ''
        return readPage(await call(http, 'GET', spacePath(http, `/pages/${encodeURIComponent(page)}${version}`)))
    }
    if (action === 'keepPage') {
        return readPage(await call(http, 'PUT', spacePath(http, `/pages/${encodeURIComponent(page)}/kept`), { kept: args.kept === true }))
    }
    if (action === 'refreshPage') {
        return readPage(await call(http, 'POST', spacePath(http, `/pages/${encodeURIComponent(page)}/refresh`)))
    }
    if (action === 'askPage') {
        const text = typeof args.text === 'string' ? args.text : undefined
        return readAsk(await call(http, 'POST', spacePath(http, `/pages/${encodeURIComponent(page)}/ask`), text ? { text } : {}))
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
    return `/api/spaces/${encodeURIComponent(http.spaceId!)}${rest}`
}
