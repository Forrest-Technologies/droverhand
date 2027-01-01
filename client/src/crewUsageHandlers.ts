import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf, periodOf, readBotRunsUsage, readCrewUsage, readProviderLimits, usageQuery, zoneOf } from './crewUsage.ts'

export const crewUsageActions = ['crewUsage', 'providerLimits'] as const

export async function handleCrewUsage(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'providerLimits') {
        return readProviderLimits(await call(http, 'GET', spacePath(http, '/usage/limits')))
    }
    if (action === 'crewUsage') {
        const query = usageQuery(periodOf(args), zoneOf(args))
        const botId = botIdOf(args)
        if (botId) {
            return readBotRunsUsage(
                await call(http, 'GET', spacePath(http, `/usage/bots/${encodeURIComponent(botId)}/runs${query}`)),
            )
        }
        return readCrewUsage(await call(http, 'GET', spacePath(http, `/usage${query}`)), http.spaceId)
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
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
