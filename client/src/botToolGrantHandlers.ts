import { connectionChanges } from './connectionAssignments.ts'
import { groupOptions, toolGroups } from './toolGroups.ts'
import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { readApprovals } from './botEditor.ts'
import {
    approvalChoiceOf,
    botIdOf,
    connectionIdOf,
    definitionHashOf,
    grantOf,
    GrantProblem,
    readBotTool,
    readBotTools,
    readConnectionTools,
    readListedTools,
    refuseGrant,
    refuseReview,
    refuseSpaceLevel,
    reviewOf,
    StaleToolReview,
    type ToolReview,
    toolIdOf,
} from './botToolGrants.ts'

export const botToolGrantActions = ['tools', 'grant', 'grantGroup', 'setApprovals', 'toolChange', 'acceptToolChange'] as const

export async function handleBotToolGrant(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'tools') {
        return readBotTools(await call(http, 'GET', botPath(http, botIdOf(args), '/tools')), !!args.connection)
    }
    if (action === 'grantGroup') {
        const path = botPath(http, botIdOf(args), '/tools')
        const custom = args.changes !== undefined
        const listed = readBotTools(await call(http, 'GET', path), custom)
        const group = toolGroups(listed).find((item) => item.id === args.group)
        if (!group || JSON.stringify(group.tools) !== JSON.stringify(args.reviewed)) {
            throw new ApiError(409, 'The tools changed. Reload them and review access again.')
        }
        const grants = !custom
            ? groupOptions(group, true).find(option => option.choice === args.choice && !option.disabled)
                ?.changes.map(({ tool, grant }) => ({ toolId: toolIdOf(tool), grant }))
            : connectionChanges(group, args.changes)
        if (!grants?.length) throw new GrantProblem('Choose a different access level.')
        const expected = new Map(grants.map(({ toolId, grant }) => [toolId, grant]))
        if (expected.size !== grants.length) throw new GrantProblem('Each tool must be listed once.')
        const versions = new Map(group.tools.map(tool => [tool.toolId, tool.definitionHash]))
        const saved = readBotTools(await call(http, 'PUT', path, { grants }), custom)
        for (const tool of saved) {
            if (expected.get(tool.toolId) !== tool.grant || tool.groupId !== group.id ||
                (custom && (tool.state !== 'available' || versions.get(tool.toolId) !== tool.definitionHash))) {
                throw new GrantProblem('Unexpected access returned. Reload tools to check the result.')
            }
            expected.delete(tool.toolId)
        }
        if (expected.size) throw new GrantProblem('Some changes could not be verified. Reload tools to check the result.')
        return saved
    }
    if (action === 'grant') {
        const botId = botIdOf(args)
        const toolId = toolIdOf(args)
        const grant = grantOf(args)
        const listed = readBotTools(await call(http, 'GET', botPath(http, botId, '/tools')))
        const current = listed.find((tool) => tool.toolId === toolId)
        if (!current) throw new ApiError(404, 'That tool is gone.')
        if (args.reviewed && JSON.stringify(current) !== JSON.stringify(args.reviewed)) {
            throw new ApiError(409, 'This tool changed. Reload it before changing access.')
        }
        refuseGrant(current, grant)
        const saved = readBotTool(await call(http, 'PUT', botPath(http, botId, `/tools/${encodeURIComponent(toolId)}`), { grant }))
        if (saved.toolId !== toolId || saved.grant !== grant || saved.groupId !== current.groupId) {
            throw new GrantProblem('Couldn’t verify this change. Reload tools to check access.')
        }
        return saved
    }
    if (action === 'setApprovals') {
        const choice = approvalChoiceOf(args)
        const current = readApprovals(await call(http, 'GET', spacePath(http, '/approvals')))
        refuseSpaceLevel(current, choice.level)
        return readApprovals(await call(http, 'PUT', spacePath(http, '/approvals'), choice))
    }
    if (action === 'toolChange') {
        return loadReview(http, botIdOf(args), toolIdOf(args), connectionIdOf(args))
    }
    if (action === 'acceptToolChange') {
        const botId = botIdOf(args)
        const toolId = toolIdOf(args)
        const shownHash = definitionHashOf(args)
        const listed = readListedTools(await call(http, 'GET', botPath(http, botId, '/tools')))
        const tool = listed.find((item) => item.toolId === toolId)
        if (!tool) throw new ApiError(404, 'That tool is gone.')
        const review = refuseReview(tool, shownHash, connectionIdOf(args))
        try {
            await call(
                http,
                'POST',
                spacePath(
                    http,
                    `/tool-connections/${encodeURIComponent(review.connectionId)}/tools/${encodeURIComponent(toolId)}/review`,
                ),
                { definitionHash: shownHash },
            )
        } catch (error) {
            if (error instanceof ApiError && error.status === 409) {
                throw new StaleToolReview(await loadReview(http, botId, toolId, review.connectionId))
            }
            throw error
        }
        const saved = readListedTools(await call(http, 'GET', botPath(http, botId, '/tools'))).find(
            (item) => item.toolId === toolId,
        )
        if (!saved) throw new ApiError(404, 'That tool is gone.')
        if (saved.grant !== tool.grant) throw new GrantProblem('Accepting a change does not rewrite this bot’s grant.')
        return readBotTool(saved)
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function loadReview(
    http: ScopedHttp,
    botId: string,
    toolId: string,
    connectionId: string | null,
): Promise<ToolReview> {
    const listed = readListedTools(await call(http, 'GET', botPath(http, botId, '/tools')))
    const tool = listed.find((item) => item.toolId === toolId)
    if (!tool) throw new ApiError(404, 'That tool is gone.')
    const review = reviewOf(tool)
    if (connectionId && connectionId !== review.connectionId) {
        throw new GrantProblem('That tool belongs to another connection.')
    }
    const connected = readConnectionTools(
        await call(http, 'GET', spacePath(http, `/tool-connections/${encodeURIComponent(review.connectionId)}/tools`)),
    )
    const match = connected.find((item) => item.id === toolId)
    if (!match || match.definitionHash !== review.definitionHash || !match.inputSchema?.trim()) {
        throw new ApiError(409, "The tool definition could not be verified. Reload it before reviewing.")
    }
    return {
        ...reviewOf({ ...tool, reviewed: match.reviewed ?? tool.reviewed }, match.inputSchema),
        title: match.title ?? tool.title,
        serverHint: match.serverHint,
    }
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

export { GrantProblem, StaleToolReview }
