import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { definitionHashOf, toolIdOf } from './botToolGrants.ts'
import {
    connectionIdOf, createServerBody, headerBody, readCatalogTools, readDiscovery,
    pastedReturn, pasteProblem, readListedConnectionTools, readSignInFinish, readSignInStart, readToolConnections,
    readToolServer, settingsBody, ToolConnectionProblem, toolScheme,
} from './toolConnections.ts'
import { readCatalog } from './toolCatalog.ts'
import { readApiPreview } from './openapiDocument.ts'

export const toolConnectionActions = [
    'toolConnections', 'connectionTools', 'createToolConnection', 'updateToolConnection',
    'replaceToolHeader', 'refreshToolConnection', 'removeToolConnection', 'beginToolSignIn',
    'finishToolSignIn', 'removeToolSignIn', 'reviewConnectionTool', 'reviewConnectionTools',
    'toolCatalog', 'connectToolCatalog', 'previewApiDocument', 'createApiDocument',
    'listApiOperations', 'updateApiOperations',
] as const

export const toolConnectionWrites = toolConnectionActions.filter(
    (action) => action !== 'toolConnections' && action !== 'connectionTools'
        && action !== 'toolCatalog' && action !== 'listApiOperations',
)

export async function handleToolConnections(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const root = `/api/spaces/${encodeURIComponent(http.spaceId)}/tool-connections`
    if (action === 'toolCatalog') {
        const query = typeof args.q === 'string' && args.q.trim() ? '?q=' + encodeURIComponent(args.q.trim()) : ''
        return readCatalog(await call(http, 'GET', `/api/spaces/${encodeURIComponent(http.spaceId)}/tool-catalog` + query))
    }
    if (action === 'connectToolCatalog') {
        const entry = typeof args.entry === 'string' ? args.entry : ''
        if (!/^[a-z][a-z0-9-]{1,62}$/.test(entry)) throw new ToolConnectionProblem('Choose a tool server from the catalog.')
        const body = typeof args.headerValue === 'string' ? { headerValue: args.headerValue } : {}
        return readDiscovery(await call(http, 'POST', `/api/spaces/${encodeURIComponent(http.spaceId)}/tool-catalog/${encodeURIComponent(entry)}/connect`, body))
    }
    if (action === 'toolConnections') {
        const value = await call(http, 'GET', root)
        return args.view === 'editor' && Array.isArray(value)
            ? value.map((item) => readToolServer(item))
            : readToolConnections(value)
    }
    if (action === 'createToolConnection') {
        return readDiscovery(await call(http, 'POST', root, createServerBody(args)))
    }
    if (action === 'previewApiDocument') {
        return readApiPreview(await call(http, 'POST', root + '/api-documents/preview', apiDocumentBody(args)))
    }
    if (action === 'createApiDocument') {
        return readDiscovery(await call(http, 'POST', root + '/api-documents', apiCreateBody(args)))
    }
    if (!toolConnectionActions.some((name) => name === action)) {
        throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
    }
    const connection = connectionIdOf(args)
    const path = root + '/' + connection
    switch (action) {
        case 'connectionTools': {
            const value = await call(http, 'GET', path + '/tools')
            return args.view === 'editor' ? readCatalogTools(value, connection) : readListedConnectionTools(value)
        }
        case 'refreshToolConnection':
            return readDiscovery(await call(http, 'POST', path + '/refresh'), connection)
        case 'updateToolConnection': {
            const body = settingsBody(args)
            if (!Object.keys(body).length) throw new ToolConnectionProblem('Change a setting before saving.')
            return readToolServer(await call(http, 'PUT', path, body), connection)
        }
        case 'replaceToolHeader':
            return readToolServer(await call(http, 'PUT', path + '/header', headerBody(args)), connection)
        case 'removeToolConnection':
            await call(http, 'DELETE', path)
            return
        case 'removeToolSignIn':
            await call(http, 'DELETE', path + '/sign-in')
            return
        case 'beginToolSignIn': {
            const returnTo = args.native === true ? toolScheme : '/'
            return readSignInStart(await call(http, 'POST', path + '/sign-in', { returnTo }))
        }
        case 'finishToolSignIn': {
            if (typeof args.address === 'string') {
                const address = pastedReturn(args.address)
                if (!address) throw new ToolConnectionProblem(pasteProblem)
                const result = await call(http, 'POST', '/api/tool-sign-ins/finish', { address })
                return readSignInFinish(result, http.spaceId, connection)
            }
            const ticket = args.ticket
            if (typeof ticket !== 'string' || !/^[A-Za-z0-9_-]{1,4096}$/.test(ticket)) {
                throw new ToolConnectionProblem('Invalid sign-in return. Start again.')
            }
            const result = await call(http, 'POST', '/api/tool-sign-ins/finish', { ticket })
            return readSignInFinish(result, http.spaceId, connection)
        }
        case 'reviewConnectionTools': {
            if (!Array.isArray(args.tools) || !args.tools.length) {
                throw new ToolConnectionProblem('Reload the tools before accepting changes.')
            }
            const tools = args.tools.map(item => ({ toolId: toolIdOf(item), definitionHash: definitionHashOf(item) }))
            if (new Set(tools.map(item => item.toolId)).size !== tools.length) {
                throw new ToolConnectionProblem('Each tool must appear once.')
            }
            await call(http, 'POST', path + '/tools/review', { tools })
            return
        }
        case 'listApiOperations':
            return readApiPreview(await call(http, 'GET', path + '/operations'))
        case 'updateApiOperations': {
            if (!Array.isArray(args.operations)) {
                throw new ToolConnectionProblem('Pick the operations to keep.')
            }
            return readDiscovery(await call(http, 'PUT', path + '/operations', { operations: args.operations }), connection)
        }
        case 'reviewConnectionTool': {
            const id = toolIdOf(args)
            const definitionHash = definitionHashOf(args)
            const saved = await call(http, 'POST', path + '/tools/' + id + '/review', { definitionHash })
            const [tool] = readCatalogTools([saved], connection)
            if (tool.id !== id || tool.needsReview) throw new ToolConnectionProblem('Reload to check this change.')
            return tool
        }
    }
}

function apiDocumentBody(args: Record<string, unknown>) {
    const url = typeof args.url === 'string' ? args.url.trim() : ''
    const document = typeof args.document === 'string' ? args.document : ''
    if (url) return { url }
    if (document.trim()) return { document }
    throw new ToolConnectionProblem('Give the description as an address or as text.')
}

function apiCreateBody(args: Record<string, unknown>) {
    const name = typeof args.name === 'string' ? args.name.trim() : ''
    const baseUrl = typeof args.baseUrl === 'string' ? args.baseUrl.trim() : ''
    if (!name) throw new ToolConnectionProblem('Give the connection a name.')
    if (!baseUrl) throw new ToolConnectionProblem('Confirm the host calls go to.')
    if (!Array.isArray(args.operations)) throw new ToolConnectionProblem('Pick the operations to keep.')
    const body: Record<string, unknown> = {
        ...apiDocumentBody(args),
        name,
        baseUrl,
        operations: args.operations,
    }
    if (typeof args.headerValue === 'string' && args.headerValue) {
        body.headerName = typeof args.headerName === 'string' && args.headerName.trim()
            ? args.headerName.trim()
            : 'Authorization'
        body.headerValue = args.headerValue
    }
    return body
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    try {
        const result = await http.request(method, path, body)
        if (result.status < 200 || result.status >= 300) throw new ApiError(result.status, '')
        return result.value
    } catch (error) {
        // A rejected credential or provider URL can occur in a problem body. Only use the status.
        if (!(error instanceof ApiError) && !(error instanceof TypeError) && method === 'GET') throw error
        const status = error instanceof ApiError ? error.status : 0
        if (status === 403) throw new ApiError(status, 'You don’t have permission to do that. Ask a space admin.')
        if (status === 404) throw new ApiError(status, 'This connection or tool is gone. Return to the list and reload.')
        if (status === 409) throw new ApiError(status, method === 'DELETE'
            ? 'An extension owns this connection. Remove the extension first.'
            : 'The definition changed again. Review the latest version before accepting.')
        if (status === 400) throw new ApiError(status, 'Check the address, authentication details and server policy.')
        throw new ApiError(status, method === 'GET'
            ? 'Couldn’t load the saved list. Check your connection and try again.'
            : 'Couldn’t confirm the change. Reload the connection before trying again.')
    }
}
