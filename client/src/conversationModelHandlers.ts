import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { chooseBodyOf, readChoice, threadIdOf } from './conversationModel.ts'

export const conversationModelActions = ['models', 'choose'] as const

export async function handleConversationModel(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    const threadId = threadIdOf(args)
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/threads/${encodeURIComponent(threadId)}`
    if (action === 'models') {
        return readChoice(await call(http, 'GET', `${path}/models?allConnections=true`))
    }
    if (action === 'choose') {
        return readChoice(await call(http, 'PUT', `${path}/model?allConnections=true`, chooseBodyOf(args)))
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
