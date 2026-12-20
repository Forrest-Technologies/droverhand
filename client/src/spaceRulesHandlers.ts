// Contract v1 rules for every bot in a space. The server owns authorization and validation. It has
// no version or ETag for a rule, so a change or removal reads the list again and compares it with
// the rule the person reviewed. That narrows the chance of overwriting another edit, not to zero.

import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    readBotRule,
    readBotRuleOptions,
    ruleBodyOf,
    RuleProblem,
    type BotRule,
    type BotRuleBody,
} from './botRules.ts'

export type SpaceRule = BotRule & {
    /** The bots this rule is switched off for, sorted. */
    offFor: string[]
}

// The migration register reads these names from the literal list, so none of them is spread in.
export const spaceRuleActions = [
    'spaceRules',
    'spaceRuleOptions',
    'createSpaceRule',
    'updateSpaceRule',
    'removeSpaceRule',
] as const

export const spaceRuleWrites = spaceRuleActions.filter((name) => name !== 'spaceRules' && name !== 'spaceRuleOptions')

export async function handleSpaceRules(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'spaceRules') {
        return readSpaceRules(await call(http, 'GET', ''))
    }
    if (action === 'spaceRuleOptions') {
        return readBotRuleOptions(await call(http, 'GET', '/options'))
    }
    if (action === 'createSpaceRule') {
        return readSpaceRule(await call(http, 'POST', '', spaceRuleBody(args)))
    }
    if (action === 'updateSpaceRule') {
        const body = spaceRuleBody(args)
        const current = await unchanged(http, args.reviewed)
        // An older server moves a rule sent without a position to the end, which changes which rule decides.
        body.position ??= current.position
        return readSpaceRule(await call(http, 'PUT', `/${encodeURIComponent(current.id)}`, body))
    }
    if (action === 'removeSpaceRule') {
        const current = await unchanged(http, args.reviewed)
        await call(http, 'DELETE', `/${encodeURIComponent(current.id)}`)
        return undefined
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

export function readSpaceRules(value: unknown): SpaceRule[] {
    if (!Array.isArray(value)) throw new RuleProblem('The server’s rules could not be read.')
    return value.map(readSpaceRule)
}

export function readSpaceRule(value: unknown): SpaceRule {
    const rule = readBotRule(value)
    const offFor = (value as Record<string, unknown>).offFor ?? []
    if (!rule.allBots || rule.botId !== null || !Array.isArray(offFor) || offFor.some((id) => typeof id !== 'string')) {
        throw new RuleProblem('The server’s rule for all bots could not be read.')
    }
    return { ...rule, offFor: [...(offFor as string[])].sort() }
}

function spaceRuleBody(args: Record<string, unknown>): BotRuleBody {
    if (!args.rule || typeof args.rule !== 'object') throw new RuleProblem('The rule could not be read.')
    const body = ruleBodyOf({ rule: args.rule })
    // Left out, the server reads this as off and unlocks a locked rule.
    if (body.locked === undefined) throw new RuleProblem('Choose whether the rule is locked.')
    return body
}

async function unchanged(http: ScopedHttp, reviewed: unknown): Promise<SpaceRule> {
    let seen: SpaceRule
    try {
        seen = readSpaceRule(reviewed)
    } catch {
        throw new RuleProblem('Reload the rule before changing it.')
    }
    const current = readSpaceRules(await call(http, 'GET', '')).find((rule) => rule.id === seen.id)
    if (!current) throw new ApiError(404, 'That rule is gone.')
    if (JSON.stringify(current) !== JSON.stringify(seen)) {
        throw new ApiError(409, 'The rule changed. Reload it and try again.')
    }
    return current
}

async function call(http: ScopedHttp, method: string, rest: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    const path = `/api/spaces/${encodeURIComponent(http.spaceId)}/rules${rest}`
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        if (error instanceof ApiError && error.status === 403) {
            throw new ApiError(403, 'Only owners and admins of this space can manage rules for all bots.')
        }
        if (error instanceof ApiError && error.status === 404) {
            throw new ApiError(404, 'That rule or space is no longer available.')
        }
        throw error
    }
}
