// Contract v1 bot rules: project BotRuleResponse, BotRuleOptions, SentenceReading, and TryRulesResponse.
// The server owns authorization and evaluation. This module only reads wire shapes, builds request bodies,
// and refuses a sentence the server would reject before asking a decision model.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const checkpoints = ['before_tool', 'after_tool', 'before_reply', 'message_arrives'] as const
const effects = ['redact', 'ask', 'block', 'stop'] as const
const sentenceOffers = ['available', 'no_decision_model', 'turned_off'] as const
const judgments = ['applies', 'passes', 'unsure', 'failed'] as const
const conditionKinds = [
    'tool_is',
    'tool_kind',
    'text_contains',
    'text_matches',
    'not_in_list',
    'text_holds',
    'time_is',
    'run_exceeds',
    'judged',
] as const

export const sentenceLineProblem = 'Write the rule as one line of up to 200 characters.'
export const inheritedRuleProblem = 'This rule is inherited and cannot be changed from this bot.'
export const spaceRuleToggleProblem = 'Only an unlocked rule for all bots can be switched off for this bot.'
export const maxSentenceLength = 200

export class RuleProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'RuleProblem'
    }
}

export type RuleCheckpoint = (typeof checkpoints)[number]
export type RuleEffect = (typeof effects)[number]
export type SentenceOffer = (typeof sentenceOffers)[number]
export type RuleJudgment = (typeof judgments)[number]
export type RuleConditionKind = (typeof conditionKinds)[number]

export type RuleCondition = {
    kind: string
    tools?: string[]
    toolKinds?: string[]
    argument?: string
    entries?: string[]
    pattern?: string
    builtin?: string
    from?: string
    to?: string
    weekdays?: string[]
    timeZone?: string
    counter?: string
    limit?: number
    statement?: string
    minConfidence?: number
}

export type BotRule = {
    id: string
    botId: string | null
    botName: string
    inherited: boolean
    name: string
    enabled: boolean
    position: number
    checkpoint: string
    effect: string
    conditions: RuleCondition[]
    notes: string[]
    allBots: boolean
    locked: boolean
    offHere: boolean
}

export type BotRuleBody = {
    name: string
    enabled: boolean
    checkpoint: string
    effect: string
    conditions: RuleCondition[]
    position?: number
    locked?: boolean
}

export type BotRuleOptions = {
    writtenPatterns: boolean
    sentenceRules: SentenceOffer
}

export type SentenceReading = {
    draft: BotRuleBody
    note: string | null
}

export type TryRulesRequest = {
    checkpoint: string
    tool: string | null
    json: string | null
    text: string | null
    draft?: BotRuleBody
    draftRuleId?: string
}

export type TryRulesResult = {
    effect: string | null
    ruleId: string | null
    ruleName: string | null
    why: string | null
    redactedText: string | null
    redactedJson: string | null
    applied: string[]
    catchesCommonForms: boolean
    judgment: string | null
    probability: number | null
}

export function botIdOf(args: Record<string, unknown>): string {
    return idOf(args.bot, 'Choose a bot of this space.')
}

export function ruleIdOf(args: Record<string, unknown>): string {
    const value = typeof args.rule === 'string' && args.rule ? args.rule : args.ruleId
    return idOf(value, 'Choose a rule of this bot.')
}

export function enabledOf(args: Record<string, unknown>): boolean {
    if (typeof args.enabled !== 'boolean') throw new RuleProblem('Choose whether the rule is on.')
    return args.enabled
}

export function onOf(args: Record<string, unknown>): boolean {
    if (typeof args.on === 'boolean') return args.on
    if (typeof args.enabled === 'boolean') return args.enabled
    throw new RuleProblem('Choose whether the rule for all bots is on for this bot.')
}

export function sentenceOf(args: Record<string, unknown>): string {
    if (typeof args.sentence !== 'string') throw new RuleProblem(sentenceLineProblem)
    const sentence = args.sentence.trim()
    if (!sentence || sentence.length > maxSentenceLength || hasControl(args.sentence) || args.sentence.includes('\n')) {
        throw new RuleProblem(sentenceLineProblem)
    }
    return sentence
}

export function readBotRules(value: unknown): BotRule[] {
    if (!Array.isArray(value)) throw unreadable('rules')
    return value.map(readBotRule)
}

export function readBotRule(value: unknown): BotRule {
    const record = objectOf(value, 'rule')
    const rule: BotRule = {
        id: uuid(record, 'id'),
        botId: optionalUuid(record.botId),
        botName: typeof record.botName === 'string' ? record.botName : '',
        inherited: record.inherited === true,
        name: text(record, 'name'),
        enabled: record.enabled === true,
        position: integer(record, 'position'),
        checkpoint: text(record, 'checkpoint'),
        effect: text(record, 'effect'),
        conditions: readConditions(record.conditions),
        notes: strings(record.notes),
        allBots: record.allBots === true,
        locked: record.locked === true,
        offHere: record.offHere === true,
    }
    return rule
}

export function readBotRuleOptions(value: unknown): BotRuleOptions {
    const record = objectOf(value, 'rule options')
    if (typeof record.writtenPatterns !== 'boolean') throw unreadable('writtenPatterns')
    const sentenceRules = record.sentenceRules
    if (sentenceRules !== 'available' && sentenceRules !== 'no_decision_model' && sentenceRules !== 'turned_off') {
        throw unreadable('sentenceRules')
    }
    return { writtenPatterns: record.writtenPatterns, sentenceRules }
}

export function readSentenceReading(value: unknown): SentenceReading {
    const record = objectOf(value, 'sentence reading')
    return {
        draft: readBotRuleBody(record.draft),
        note: typeof record.note === 'string' && record.note ? record.note : null,
    }
}

export function readTryRulesResult(value: unknown): TryRulesResult {
    const record = objectOf(value, 'rule trial')
    if (!Array.isArray(record.applied) || record.applied.some((item) => typeof item !== 'string')) {
        throw unreadable('applied')
    }
    const judgment = record.judgment
    if (judgment != null && judgment !== 'applies' && judgment !== 'passes' && judgment !== 'unsure' && judgment !== 'failed') {
        throw unreadable('judgment')
    }
    return {
        effect: optionalText(record.effect),
        ruleId: optionalUuid(record.ruleId),
        ruleName: optionalText(record.ruleName),
        why: optionalText(record.why),
        redactedText: optionalText(record.redactedText),
        redactedJson: optionalText(record.redactedJson),
        applied: record.applied as string[],
        catchesCommonForms: record.catchesCommonForms === true,
        judgment: typeof judgment === 'string' ? judgment : null,
        probability: optionalNumber(record.probability),
    }
}

export function ruleBodyOf(args: Record<string, unknown>): BotRuleBody {
    const source = isRecord(args.rule) ? args.rule : args
    return readBotRuleBody(source, true)
}

export function tryRequestOf(args: Record<string, unknown>): TryRulesRequest {
    const checkpoint = typeof args.checkpoint === 'string' ? args.checkpoint : ''
    if (!checkpoints.some((item) => item === checkpoint)) {
        throw new RuleProblem('Choose when the sample is checked.')
    }
    const request: TryRulesRequest = {
        checkpoint,
        tool: optionalArg(args.tool),
        json: optionalArg(args.json),
        text: optionalArg(args.text),
    }
    if (args.draft != null) request.draft = readBotRuleBody(args.draft, true)
    if (typeof args.draftRuleId === 'string' && args.draftRuleId) {
        request.draftRuleId = idOf(args.draftRuleId, 'Choose a rule of this bot.')
    }
    return request
}

export function bodyFromRule(rule: BotRule, enabled = rule.enabled): BotRuleBody {
    const body: BotRuleBody = {
        name: rule.name,
        enabled,
        checkpoint: rule.checkpoint,
        effect: rule.effect,
        conditions: rule.conditions,
    }
    if (rule.locked) body.locked = true
    return body
}

export function ownRule(listed: BotRule[], ruleId: string): BotRule {
    const current = listed.find((rule) => rule.id === ruleId)
    if (!current) throw new RuleProblem('That rule is gone.')
    if (current.inherited || current.allBots) throw new RuleProblem(inheritedRuleProblem)
    return current
}

export function spaceRuleForBot(listed: BotRule[], ruleId: string): BotRule {
    const current = listed.find((rule) => rule.id === ruleId)
    if (!current) throw new RuleProblem('That rule is gone.')
    if (!current.allBots || !current.enabled || current.locked) throw new RuleProblem(spaceRuleToggleProblem)
    return current
}

function readBotRuleBody(value: unknown, writing = false): BotRuleBody {
    const record = objectOf(value, 'rule')
    const name = typeof record.name === 'string' ? record.name.trim() : ''
    if (!name) throw writing ? new RuleProblem('Give the rule a name.') : unreadable('name')
    if (typeof record.enabled !== 'boolean') {
        throw writing ? new RuleProblem('Choose whether the rule is on.') : unreadable('enabled')
    }
    const checkpoint = typeof record.checkpoint === 'string' ? record.checkpoint : ''
    const effect = typeof record.effect === 'string' ? record.effect : ''
    if (!checkpoints.some((item) => item === checkpoint)) {
        throw writing ? new RuleProblem('Choose when the rule is checked.') : unreadable('checkpoint')
    }
    if (!effects.some((item) => item === effect)) {
        throw writing ? new RuleProblem('Choose what the rule does.') : unreadable('effect')
    }
    const body: BotRuleBody = {
        name,
        enabled: record.enabled,
        checkpoint,
        effect,
        conditions: readConditions(record.conditions, writing),
    }
    if (record.position != null && record.position !== '') body.position = integer(record, 'position')
    if (typeof record.locked === 'boolean') body.locked = record.locked
    return body
}

function readConditions(value: unknown, writing = false): RuleCondition[] {
    if (value == null) return []
    if (!Array.isArray(value)) throw writing ? new RuleProblem('The rule conditions could not be read.') : unreadable('conditions')
    return value.map((item) => readCondition(item, writing))
}

function readCondition(value: unknown, writing: boolean): RuleCondition {
    const record = objectOf(value, 'condition')
    const kind = typeof record.kind === 'string' ? record.kind : ''
    if (!kind) throw writing ? new RuleProblem('Choose a condition.') : unreadable('kind')
    const condition: RuleCondition = { kind }
    if (Array.isArray(record.tools)) condition.tools = strings(record.tools)
    if (Array.isArray(record.toolKinds)) condition.toolKinds = strings(record.toolKinds)
    if (typeof record.argument === 'string' && record.argument) condition.argument = record.argument
    if (Array.isArray(record.entries)) condition.entries = strings(record.entries)
    if (typeof record.pattern === 'string' && record.pattern) condition.pattern = record.pattern
    if (typeof record.builtin === 'string' && record.builtin) condition.builtin = record.builtin
    if (typeof record.from === 'string' && record.from) condition.from = record.from
    if (typeof record.to === 'string' && record.to) condition.to = record.to
    if (Array.isArray(record.weekdays)) condition.weekdays = strings(record.weekdays)
    if (typeof record.timeZone === 'string' && record.timeZone) condition.timeZone = record.timeZone
    if (typeof record.counter === 'string' && record.counter) condition.counter = record.counter
    const limit = optionalNumber(record.limit)
    if (limit != null) condition.limit = limit
    if (typeof record.statement === 'string' && record.statement) condition.statement = record.statement
    const minConfidence = optionalNumber(record.minConfidence)
    if (minConfidence != null) {
        if (writing && (minConfidence < 0.5 || minConfidence > 0.99)) {
            throw new RuleProblem('How sure is a percent from 50 to 99.')
        }
        condition.minConfidence = minConfidence
    }
    return condition
}

function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw new RuleProblem(missing)
    return value
}

function uuid(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable(field)
    return value
}

function optionalUuid(value: unknown): string | null {
    if (value == null || value === '') return null
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable('id')
    return value
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value)
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function optionalText(value: unknown): string | null {
    return typeof value === 'string' && value ? value : null
}

function optionalArg(value: unknown): string | null {
    return typeof value === 'string' ? value : null
}

function integer(record: Record<string, unknown>, field: string): number {
    const value = record[field]
    const number = typeof value === 'number' ? value : typeof value === 'string' && value ? Number(value) : NaN
    if (!Number.isInteger(number)) throw unreadable(field)
    return number
}

function optionalNumber(value: unknown): number | null {
    if (value == null || value === '') return null
    const number = typeof value === 'number' ? value : typeof value === 'string' ? Number(value) : NaN
    if (!Number.isFinite(number)) throw unreadable('number')
    return number
}

function strings(value: unknown): string[] {
    if (value == null) return []
    if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) throw unreadable('list')
    return value as string[]
}

function hasControl(value: string): boolean {
    for (const char of value) {
        const code = char.charCodeAt(0)
        if (code < 32 || code === 127) return true
    }
    return false
}

function unreadable(field: string): RuleProblem {
    return new RuleProblem(`The server’s ${field} could not be read.`)
}
