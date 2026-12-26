import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readChatsModel, type ChatsModel } from './chatsModel.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const chatsModelActions = ['chatsModel', 'setChatsModel'] as const

/** A setting left open in another space must not change this one. */
export const chatsModelWrites = ['setChatsModel'] as const

export async function handleChatsModel(http: ScopedHttp, action: string, args: Record<string, unknown> = {}): Promise<ChatsModel> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/chats/model`
    if (action === 'chatsModel') return readChatsModel((await http.request('GET', path)).value)
    if (action !== 'setChatsModel') throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
    const model = typeof args.model === 'string' && args.model ? args.model : null
    const modelConnectionId = typeof args.connection === 'string' && args.connection ? args.connection : null
    if (!model !== !modelConnectionId) throw new Error('Choose a model.')
    try {
        return readChatsModel((await http.request('PUT', path, { modelConnectionId, model })).value)
    } catch (error) {
        if (error instanceof ApiError && error.status === 403) {
            throw new ApiError(403, 'Only owners and admins of this space can change the model for your chats.')
        }
        throw error
    }
}
