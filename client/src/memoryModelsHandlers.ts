import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { connectionIdOf } from './botEditor.ts'
import {
    MemoryModelsProblem,
    memoryUseOf,
    notServerOwner,
    readMemoryModels,
    type MemoryModelSaved,
    type MemoryModels,
} from './memoryModels.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const memoryModelActions = ['memoryModels', 'chooseMemoryModel', 'turnOffMemoryModel'] as const

/** A choice names a connection of the open space, so a form left open in another space must not send one. */
export const memoryModelWrites = ['chooseMemoryModel', 'turnOffMemoryModel'] as const

const path = '/api/memory-models'

export async function handleMemoryModels(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<MemoryModels | MemoryModelSaved | undefined> {
    if (action === 'memoryModels') return readMemoryModels(await call(http, 'GET', path))
    if (action === 'chooseMemoryModel') {
        const use = memoryUseOf(args.use)
        const connectionId = connectionIdOf(args)
        const model = typeof args.model === 'string' ? args.model.trim() : ''
        if (!model) throw new MemoryModelsProblem('Choose a model.')
        const body = { spaceId: http.spaceId, connectionId, model, confirm: args.confirm === true }
        try {
            return { models: readMemoryModels(await call(http, 'PUT', `${path}/${use}`, body)) }
        } catch (error) {
            // The server asks before a change that makes it build what is remembered again.
            if (error instanceof ApiError && error.status === 409 && !body.confirm) return { confirm: error.message }
            throw error
        }
    }
    if (action === 'turnOffMemoryModel') {
        await call(http, 'DELETE', `${path}/${memoryUseOf(args.use)}`)
        return undefined
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(http: ScopedHttp, method: string, to: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const result = await http.request(method, to, body).catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 404 && /^(Not Found|The server refused.*)$/.test(error.message.trim()))
            throw new ApiError(404, notServerOwner)
        throw error
    })
    if (result.status === 0 || result.status >= 400) {
        throw new ApiError(result.status, `The server refused the request (${result.status}).`)
    }
    return result.value
}
