import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readStarterListing, readStarterPreview } from './starterTemplates.ts'

export const starterTemplateActions = [
    'botTemplates', 'botTemplate', 'createBotFromTemplate',
] as const

export const starterTemplateWrites = ['createBotFromTemplate'] as const

export async function handleStarterTemplates(
    http: ScopedHttp, action: string, args: Record<string, unknown> = {},
) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const root = `/api/spaces/${encodeURIComponent(http.spaceId)}/bot-templates`
    if (action === 'botTemplates') return readStarterListing(await call(http, 'GET', root))
    const id = typeof args.template === 'string' ? args.template : ''
    if (!/^[a-z][a-z0-9-]{1,62}$/.test(id)) throw new Error('Choose a starter template.')
    if (action === 'botTemplate') return readStarterPreview(await call(http, 'GET', root + '/' + id))
    if (action === 'createBotFromTemplate') {
        const name = typeof args.name === 'string' ? args.name.trim() : ''
        const modelConnectionId = typeof args.connection === 'string' ? args.connection : ''
        const model = typeof args.model === 'string' ? args.model.trim() : ''
        if (!name) throw new Error('Give the bot a name.')
        if (!modelConnectionId || !model) throw new Error('Choose a model.')
        const parent = typeof args.parent === 'string' && args.parent ? args.parent : null
        const requestId = typeof args.key === 'string' && args.key ? args.key : undefined
        return call(http, 'POST', root + '/' + id, {
            name, modelConnectionId, model,
            ...(typeof args.timeZone === 'string' ? { timeZone: args.timeZone } : {}),
            ...(parent ? { parentBotId: parent } : {}),
            ...(requestId ? { requestId } : {}),
        })
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    const result = await http.request(method, path, body)
    if (result.status < 200 || result.status >= 300) {
        throw new ApiError(result.status, result.status === 403
            ? 'You don’t have permission to do that. Ask a space admin.'
            : 'Couldn’t use that starter template. Try again.')
    }
    return result.value
}
