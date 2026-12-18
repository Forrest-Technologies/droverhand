import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf, parentIdOf, readLifecycleBot, statusOf, toCrewBot } from './botLifecycle.ts'

export const botLifecycleActions = ['pauseBot', 'resumeBot', 'moveBot', 'duplicateBot'] as const

export async function handleBotLifecycle(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    const botId = botIdOf(args)
    if (action === 'pauseBot') {
        return statusOf(readLifecycleBot(await call(http, 'POST', botPath(http, botId, '/pause'))))
    }
    if (action === 'resumeBot') {
        return statusOf(readLifecycleBot(await call(http, 'POST', botPath(http, botId, '/resume'))))
    }
    if (action === 'duplicateBot') {
        return toCrewBot(readLifecycleBot(await call(http, 'POST', botPath(http, botId, '/duplicate'))))
    }
    if (action === 'moveBot') {
        const parentBotId = parentIdOf(args)
        return toCrewBot(
            readLifecycleBot(await call(http, 'PUT', botPath(http, botId, '/parent'), { parentBotId })),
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

function botPath(http: ScopedHttp, botId: string, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}${rest}`
}
