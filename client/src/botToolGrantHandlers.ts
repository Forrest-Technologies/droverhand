import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readApprovals } from './botEditor.ts'
import {
    approvalChoiceOf,
    botIdOf,
    grantOf,
    GrantProblem,
    readBotTool,
    readBotTools,
    refuseGrant,
    refuseSpaceLevel,
    toolIdOf,
} from './botToolGrants.ts'

export const botToolGrantActions = ['tools', 'grant', 'setApprovals'] as const

export async function handleBotToolGrant(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'tools') {
        return readBotTools(await call(http, 'GET', botPath(http, botIdOf(args), '/tools')))
    }
    if (action === 'grant') {
        const botId = botIdOf(args)
        const toolId = toolIdOf(args)
        const grant = grantOf(args)
        const listed = readBotTools(await call(http, 'GET', botPath(http, botId, '/tools')))
        const current = listed.find((tool) => tool.toolId === toolId)
        if (!current) throw new ApiError(404, 'That tool is gone.')
        refuseGrant(current, grant)
        return readBotTool(await call(http, 'PUT', botPath(http, botId, `/tools/${encodeURIComponent(toolId)}`), { grant }))
    }
    if (action === 'setApprovals') {
        const choice = approvalChoiceOf(args)
        const current = readApprovals(await call(http, 'GET', spacePath(http, '/approvals')))
        refuseSpaceLevel(current, choice.level)
        return readApprovals(await call(http, 'PUT', spacePath(http, '/approvals'), choice))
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

function botPath(http: ScopedHttp, botId: string, rest: string): string {
    return `${spacePath(http, '/bots')}/${encodeURIComponent(botId)}${rest}`
}

export { GrantProblem }
