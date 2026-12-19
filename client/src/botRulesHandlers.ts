import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    bodyFromRule,
    botIdOf,
    enabledOf,
    onOf,
    ownRule,
    readBotRule,
    readBotRuleOptions,
    readBotRules,
    readSentenceReading,
    readTryRulesResult,
    ruleBodyOf,
    ruleIdOf,
    RuleProblem,
    sentenceOf,
    spaceRuleForBot,
    tryRequestOf,
} from './botRules.ts'

export const botRuleActions = [
    'rules',
    'ruleOptions',
    'createRule',
    'updateRule',
    'removeRule',
    'enableRule',
    'readRuleSentence',
    'tryRules',
    'setSpaceRuleForBot',
] as const

export async function handleBotRules(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'rules') {
        return readBotRules(await call(http, 'GET', botPath(http, botIdOf(args), '/rules')))
    }
    if (action === 'ruleOptions') {
        return readBotRuleOptions(await call(http, 'GET', botPath(http, botIdOf(args), '/rules/options')))
    }
    if (action === 'createRule') {
        const botId = botIdOf(args)
        return readBotRule(await call(http, 'POST', botPath(http, botId, '/rules'), ruleBodyOf(args)))
    }
    if (action === 'updateRule') {
        const botId = botIdOf(args)
        const ruleId = ruleIdOf(args)
        return readBotRule(await call(http, 'PUT', botPath(http, botId, `/rules/${encodeURIComponent(ruleId)}`), ruleBodyOf(args)))
    }
    if (action === 'removeRule') {
        const botId = botIdOf(args)
        const ruleId = ruleIdOf(args)
        await call(http, 'DELETE', botPath(http, botId, `/rules/${encodeURIComponent(ruleId)}`))
        return undefined
    }
    if (action === 'enableRule') {
        const botId = botIdOf(args)
        const ruleId = ruleIdOf(args)
        const enabled = enabledOf(args)
        const current = ownRule(readBotRules(await call(http, 'GET', botPath(http, botId, '/rules'))), ruleId)
        if (args.reviewed && JSON.stringify(args.reviewed) !== JSON.stringify(current))
            throw new ApiError(409, 'The rule changed. Reload it before changing its status.')
        return readBotRule(
            await call(http, 'PUT', botPath(http, botId, `/rules/${encodeURIComponent(ruleId)}`), bodyFromRule(current, enabled)),
        )
    }
    if (action === 'readRuleSentence') {
        const botId = botIdOf(args)
        return readSentenceReading(
            await call(http, 'POST', botPath(http, botId, '/rules/read-sentence'), { sentence: sentenceOf(args) }),
        )
    }
    if (action === 'tryRules') {
        const botId = botIdOf(args)
        return readTryRulesResult(await call(http, 'POST', botPath(http, botId, '/rules/try'), tryRequestOf(args)))
    }
    if (action === 'setSpaceRuleForBot') {
        const botId = botIdOf(args)
        const ruleId = ruleIdOf(args)
        const on = onOf(args)
        const current = spaceRuleForBot(readBotRules(await call(http, 'GET', botPath(http, botId, '/rules'))), ruleId)
        if (args.reviewed && JSON.stringify(args.reviewed) !== JSON.stringify(current))
            throw new ApiError(409, 'The rule changed. Reload it before changing its status.')
        return readBotRule(
            await call(http, 'PUT', botPath(http, botId, `/space-rules/${encodeURIComponent(ruleId)}`), { on }),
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

export { RuleProblem }
