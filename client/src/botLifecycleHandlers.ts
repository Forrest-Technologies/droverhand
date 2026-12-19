import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    beneathOf,
    botIdOf,
    parentIdOf,
    planRemove,
    readCrewPlaces,
    readLifecycleBot,
    removePath,
    statusOf,
    toCrewBot,
} from './botLifecycle.ts'

export const botLifecycleActions = ['pauseBot', 'resumeBot', 'moveBot', 'duplicateBot', 'removeBot'] as const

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
    if (action === 'removeBot') {
        const beneath = beneathOf(args)
        const bots = readCrewPlaces(await call(http, 'GET', spaceBots(http)))
        if (!bots.some((item) => item.id === botId)) throw new ApiError(404, 'That bot is gone.')
        if (args.reviewedCrew) {
            const snapshot = (places: ReturnType<typeof readCrewPlaces>) =>
                JSON.stringify(places.sort((left, right) => left.id.localeCompare(right.id)))
            if (snapshot(bots) !== snapshot(readCrewPlaces(args.reviewedCrew))) {
                throw new ApiError(409, 'The crew changed. Reload it and review the bots again.')
            }
        }
        const plan = planRemove(bots, botId, beneath)
        await call(http, 'DELETE', `${botPath(http, botId, '')}${removePath(plan.beneath)}`)
        return { id: plan.bot.id, removed: true, beneath: plan.beneath }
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

function spaceBots(http: ScopedHttp): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots`
}

function botPath(http: ScopedHttp, botId: string, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}${rest}`
}
