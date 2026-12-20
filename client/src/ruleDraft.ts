import type { BotRuleBody, BotRuleOptions, RuleCondition } from './botRules.ts'

export const moments: Record<string, string> = {
    before_tool: 'Before a tool runs',
    after_tool: 'After a tool answers',
    before_reply: 'Before the bot replies',
    message_arrives: 'When a message arrives',
}
export const effects: Record<string, string> = {
    ask: 'Ask for approval',
    block: 'Block it',
    redact: 'Remove matching text',
    stop: 'Stop the run',
}
export const kinds: Record<string, string> = { read: 'Read', write: 'Write', critical: 'Critical' }
export const builtins: Record<string, string> = {
    card_number: 'Card number',
    email_address: 'Email address',
    key: 'Key or token',
}
export const weekdays = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
export const matches = ' (catches common forms)'
export const conditionLabels: Record<string, string> = {
    tool_kind: 'Tool access',
    tool_is: 'Tool name',
    text_contains: 'Text contains' + matches,
    text_holds: 'Type of text' + matches,
    text_matches: 'Custom pattern' + matches,
    not_in_list: 'Input outside a list',
    addresses: 'Unlisted email address' + matches,
    run_exceeds: 'Run limit',
    time_is: 'Time of day',
    judged: 'Model judgment',
}
export const atTool = (when: string) => when === 'before_tool' || when === 'after_tool'

export function conditionChoices(
    { checkpoint, conditions }: BotRuleBody,
    settings?: BotRuleOptions,
    scope: 'bot' | 'space' = 'bot',
) {
    return Object.keys(conditionLabels).filter((kind) => {
        // Named input lists require a specific tool. Space rules work across different tool sets.
        if (scope === 'space' && ['tool_is', 'not_in_list', 'judged'].includes(kind)) return false
        if (kind === 'tool_kind' || kind === 'tool_is') return atTool(checkpoint)
        if (kind === 'text_matches') return settings?.writtenPatterns
        if (kind === 'not_in_list' || kind === 'addresses') return checkpoint === 'before_tool'
        if (kind === 'judged')
            return (
                settings?.sentenceRules === 'available' &&
                (checkpoint === 'before_tool' || checkpoint === 'before_reply') &&
                !conditions.some((c) => c.kind === 'judged')
            )
        return true
    })
}

export function allowedEffects({ checkpoint, conditions }: BotRuleBody) {
    return Object.keys(effects).filter((effect) => {
        if (effect === 'ask') return checkpoint === 'before_tool'
        if (effect === 'redact')
            return (
                checkpoint !== 'message_arrives' &&
                conditions.some((c) => c.kind.startsWith('text_')) &&
                !conditions.some((c) => c.kind === 'judged')
            )
        return true
    })
}

export function describe(c: RuleCondition) {
    const subject = c.argument ? 'input “' + c.argument + '”' : 'the text'
    const entries = c.entries?.join(' or ') || '…'
    switch (c.kind) {
        case 'tool_kind':
            return 'tool access is ' + (c.toolKinds?.join(' or ') || '…')
        case 'tool_is':
            return 'the tool is ' + (c.tools?.join(' or ') || '…')
        case 'text_contains':
            return subject + ' contains ' + entries + matches
        case 'text_holds':
            return (
                subject +
                ' includes a match for ' +
                (builtins[c.builtin ?? ''] ?? '…').toLowerCase() +
                matches
            )
        case 'text_matches':
            return subject + ' matches ' + (c.pattern || '…') + matches
        case 'not_in_list':
            return (
                (c.argument ? subject : 'an email address') +
                ' is outside the list (' +
                entries +
                ')' +
                (c.argument ? '' : matches)
            )
        case 'judged':
            return (
                'the model judges “' +
                c.statement +
                '” at ' +
                Number(((c.minConfidence ?? 0.8) * 100).toFixed(2)) +
                '% confidence or higher'
            )
        case 'run_exceeds':
            return 'the run exceeds ' + (c.limit ?? '…') + ' ' + c.counter?.replaceAll('_', ' ')
        case 'time_is':
            return (
                'the time is between ' +
                c.from +
                ' and ' +
                c.to +
                ' in ' +
                c.timeZone +
                (c.weekdays?.length ? ' on ' + c.weekdays.join(', ') : '')
            )
        default:
            return c.kind
    }
}

export function sentence(rule: BotRuleBody) {
    return (
        (moments[rule.checkpoint] ?? rule.checkpoint) +
        (rule.conditions.length ? ', if ' + rule.conditions.map(describe).join(' and ') : '') +
        ', ' +
        (effects[rule.effect] ?? rule.effect).toLowerCase() +
        '.'
    )
}

export function draftProblem(
    body: BotRuleBody,
    settings?: BotRuleOptions,
    scope: 'bot' | 'space' = 'bot',
) {
    if (!body.name.trim() || body.name.trim().length > 100)
        return 'Give this rule a name of up to 100 characters.'
    if (!allowedEffects(body).includes(body.effect)) return 'Choose a different action for this check.'
    for (const c of body.conditions) {
        if (c.argument != null && !c.argument.split(',').some((part) => part.trim()))
            return 'Name at least one input to check.'
        if ((c.argument || c.kind === 'not_in_list') && body.checkpoint !== 'before_tool')
            return 'Named inputs and lists are checked before a tool runs. Change when or remove the condition.'
        if (
            c.kind === 'not_in_list' &&
            c.argument &&
            !body.conditions.some((other) => other.kind === 'tool_is')
        )
            return 'Add a tool name condition for the inputs on this list.'
        if (c.kind.startsWith('tool_') && !atTool(body.checkpoint))
            return 'Choose a tool moment or remove the tool condition.'
        if (c.kind === 'tool_kind' && !c.toolKinds?.length) return 'Choose at least one type of tool access.'
        if (c.kind === 'text_matches' && (!settings?.writtenPatterns || !c.pattern?.trim()))
            return 'Enter a permitted pattern or remove that condition.'
        if (['text_contains', 'tool_is', 'not_in_list'].includes(c.kind)) {
            const list = c.kind === 'tool_is' ? c.tools : c.entries
            if (
                !list?.length ||
                list.length > 50 ||
                list.some((entry) => !entry.trim() || entry.length > 200)
            )
                return 'Use 1 to 50 lines of up to 200 characters each, with no blank lines.'
        }
        if (
            c.kind === 'time_is' &&
            (!c.timeZone?.trim() ||
                c.from === c.to ||
                ![c.from, c.to].every((time) => /^([01]\d|2[0-3]):[0-5]\d$/.test(time ?? '')))
        )
            return 'Enter two different times in HH:mm format and a time zone.'
        if (
            c.kind === 'run_exceeds' &&
            (c.limit == null || !Number.isInteger(c.limit) || c.limit < 0 || c.limit > 1_000_000_000)
        )
            return 'Choose a whole number from 0 to 1,000,000,000.'
        if (c.kind === 'judged') {
            // Space options turn off sentence drafting even when a saved judgment is in force.
            if (scope === 'bot' && settings?.sentenceRules !== 'available')
                return 'Model judgment is unavailable. Remove that condition to continue.'
            if (!['before_tool', 'before_reply'].includes(body.checkpoint))
                return 'Use model judgment before a tool runs or before a reply.'
            if (!c.statement?.trim()) return 'Write the statement for the model to check.'
            if (c.minConfidence != null && !(c.minConfidence >= 0.5 && c.minConfidence <= 0.99))
                return 'Use a confidence from 50 to 99 percent.'
        }
    }
    return ''
}
