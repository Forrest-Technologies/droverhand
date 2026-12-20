import { bodyFromRule, type BotRuleBody } from './botRules.ts'
import { ApiError } from './http.ts'
import type { SpaceRule } from './spaceRulesHandlers.ts'

export function spaceBody(rule: SpaceRule) {
    return { ...bodyFromRule(rule), locked: rule.locked, position: rule.position }
}

export function botCount(count: number) {
    return count + (count === 1 ? ' bot' : ' bots')
}

export function impact(body: BotRuleBody, reviewed?: SpaceRule) {
    const count = reviewed?.offFor.length ?? 0
    const exceptions =
        count && body.locked
            ? 'Locking clears exceptions for ' + botCount(count) + '. Unlocking won’t restore them.'
            : ''
    const applies = !body.enabled
        ? 'This rule will be off for everyone.'
        : count && !body.locked
          ? 'This rule will stay off for ' + botCount(count) + '.'
          : 'This rule will apply to every bot, including future bots.'
    return [exceptions, applies, body.locked ? 'Locked.' : 'Can be switched off for individual bots.']
        .filter(Boolean)
        .join(' ')
}

// A failed response may follow a committed write. Check the list before offering another save.
export function spaceRuleFailure(error: unknown, writing: boolean) {
    const status = error instanceof ApiError ? error.status : 0
    if (status === 403) return 'Only owners and admins of this space can manage rules for all bots.'
    if (status === 404) return 'That rule or space is no longer available.'
    if (status === 409) return 'The rule changed. Check the latest version before editing again.'
    if (!writing) return 'Couldn’t load rules for this space. Check your connection and try again.'
    if (status === 400 || status === 422)
        return 'The server refused the change. Check the rule and space limits.'
    return 'Couldn’t confirm the change. Check the latest rules before trying again.'
}
