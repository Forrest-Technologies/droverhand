// Contract v1 chat card actions and projections for chat.outreach-cards and chat.rule-suggestions:
// DismissOutreach, GiveOutreachFeedback, and AnswerRuleSuggestion.
//
// Every request requires explicit caller intent (no automatic acceptance of rule suggestions,
// no silent clearing of outreach feedback). Every response and chat projection is copied field
// by field and rejects secret-like keys.

import { readWatched, type WatchedSource } from './botInitiative.ts'

export const outreachKinds = [
    'heads_up',
    'prep',
    'draft_ready',
    'open_loop',
    'idea',
    'morning_brief',
] as const
export type OutreachKind = (typeof outreachKinds)[number]

export const outreachStates = ['sent', 'dismissed'] as const
export type OutreachState = (typeof outreachStates)[number]

export const outreachFeedbackValues = ['useful', 'less_of_this'] as const
export type OutreachFeedback = (typeof outreachFeedbackValues)[number]

export const outreachApprovalStates = ['pending', 'approved', 'denied', 'closed'] as const
export type OutreachApprovalState = (typeof outreachApprovalStates)[number]

export const ruleSuggestionAnswers = ['yes', 'no'] as const
export type RuleSuggestionAnswer = (typeof ruleSuggestionAnswers)[number]

export const ruleSuggestionStatuses = ['waiting', 'added', 'declined', 'closed'] as const
export type RuleSuggestionStatus = (typeof ruleSuggestionStatuses)[number]

export const ruleSuggestionClosedReasons = [
    'bot_removed',
    'no_longer_editor',
    'judged_rules_off',
] as const
export type RuleSuggestionClosedReason = (typeof ruleSuggestionClosedReasons)[number]

export class ChatCardProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ChatCardProblem'
    }
}

/** A tool approval request carried by a draft_ready outreach card, with arguments supplied by the server. */
export type OutreachApproval = {
    toolCallId: string
    state: OutreachApprovalState
    arguments: string | null
}

/** Safe projection of OutreachResponse on a message or outreach action response. */
export type OutreachCard = {
    kind: OutreachKind
    state: OutreachState
    feedback: OutreachFeedback | null
    draftThreadId: string | null
    // Only message history includes draft approvals. Reload history after feedback or dismissal.
    approval: OutreachApproval | null
    /** Set on the lead's one message about itself: whether initiative is on for this person. */
    introduction: { on: boolean } | null
    /** Set on the message that says the lead looks at the person's calendar or mail from now on. */
    watching: WatchedSource[] | null
}

/** Safe projection of RuleSuggestionResponse on a message or answer response. */
export type RuleSuggestion = {
    id: string
    messageId: string
    botId: string
    sentence: string
    whatItDoes: string
    status: RuleSuggestionStatus
    ruleId: string | null
    closedReason: RuleSuggestionClosedReason | null
    allBots: boolean
}

/** Safe projection of a live `rule.suggested` run event (ids only, never the sentence). */
export type RuleSuggestionNotice = {
    suggestionId: string
    messageId: string
}

export type ChatCardScopeArgs = {
    account: string
    space: string
}

export type DismissOutreachArgs = ChatCardScopeArgs & {
    thread: string
    message: string
    stopReminding?: boolean
}

export type GiveOutreachFeedbackArgs = ChatCardScopeArgs & {
    thread: string
    message: string
    feedback: OutreachFeedback | null
}

export type AnswerRuleSuggestionArgs = ChatCardScopeArgs & {
    suggestion: string
    answer: RuleSuggestionAnswer
    allBots?: boolean
}

export type DismissOutreachRequestBody = {
    stopReminding: boolean
}

export type OutreachFeedbackRequestBody = {
    feedback: OutreachFeedback | null
}

export type AnswerRuleSuggestionRequestBody = {
    answer: RuleSuggestionAnswer
    allBots: boolean
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const secretField = /(key|secret|token|password|credential|authorization)/i

const outreachKindSet = new Set<string>(outreachKinds)
const outreachStateSet = new Set<string>(outreachStates)
const outreachFeedbackSet = new Set<string>(outreachFeedbackValues)
const outreachApprovalStateSet = new Set<string>(outreachApprovalStates)
const ruleSuggestionStatusSet = new Set<string>(ruleSuggestionStatuses)
const ruleSuggestionClosedReasonSet = new Set<string>(ruleSuggestionClosedReasons)

export function threadIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.thread, 'Choose a conversation first.')
}

export function messageIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.message, 'Choose a message first.')
}

export function suggestionIdOf(args: Record<string, unknown>): string {
    return uuidArg(args.suggestion, 'Choose a rule suggestion first.')
}

export function dismissOutreachBodyOf(args: Record<string, unknown>): DismissOutreachRequestBody {
    const raw = args.stopReminding
    if (raw === undefined) return { stopReminding: false }
    if (typeof raw !== 'boolean') {
        throw new ChatCardProblem('Choose whether to stop reminding about this topic.')
    }
    return { stopReminding: raw }
}

export function outreachFeedbackBodyOf(args: Record<string, unknown>): OutreachFeedbackRequestBody {
    if (!('feedback' in args) || args.feedback === undefined) {
        throw new ChatCardProblem('Choose useful, less of this, or null to clear your answer.')
    }
    const raw = args.feedback
    if (raw === null) return { feedback: null }
    if (typeof raw !== 'string' || !outreachFeedbackSet.has(raw)) {
        throw new ChatCardProblem('Choose useful, less of this, or null to clear your answer.')
    }
    return { feedback: raw as OutreachFeedback }
}

/**
 * Validates an explicit answer to a suggested rule.
 * Neither `answer` nor `allBots` is ever defaulted to accepting a rule.
 */
export function answerRuleSuggestionBodyOf(
    args: Record<string, unknown>,
): AnswerRuleSuggestionRequestBody {
    const answer = args.answer
    if (answer !== 'yes' && answer !== 'no') {
        throw new ChatCardProblem('Choose "yes" or "no" to answer this rule suggestion.')
    }
    const allBotsRaw = args.allBots
    if (allBotsRaw !== undefined && typeof allBotsRaw !== 'boolean') {
        throw new ChatCardProblem('Choose whether to add the rule for all bots.')
    }
    const allBots = allBotsRaw === true
    if (allBots && answer === 'no') {
        throw new ChatCardProblem('Only an accepted suggestion can be added for all bots.')
    }
    return { answer, allBots }
}

export function readOutreachCard(value: unknown): OutreachCard {
    const record = objectOf(value, 'outreach')
    rejectSecretFields(record, 'outreach')
    const kind = requiredText(record, 'kind', 'outreach')
    if (!outreachKindSet.has(kind)) throw unreadable('outreach kind')
    const state = requiredText(record, 'state', 'outreach')
    if (!outreachStateSet.has(state)) throw unreadable('outreach state')
    const feedback = nullableEnum(record, 'feedback', outreachFeedbackSet, 'outreach feedback')
    const draftThreadId = nullableUuid(record, 'draftThreadId', 'outreach draftThreadId')
    const approval =
        record.approval === undefined || record.approval === null
            ? null
            : readOutreachApproval(record.approval)
    const introduction =
        record.introduction === undefined || record.introduction === null
            ? null
            : objectOf(record.introduction, 'introduction')
    if (introduction && typeof introduction.on !== 'boolean') throw unreadable('introduction')
    return {
        kind: kind as OutreachKind,
        state: state as OutreachState,
        feedback: feedback as OutreachFeedback | null,
        draftThreadId,
        approval,
        introduction: introduction && { on: introduction.on as boolean },
        watching: record.watching === undefined || record.watching === null ? null : readWatched(record.watching),
    }
}

export function readRuleSuggestion(value: unknown, expectedId?: string): RuleSuggestion {
    const record = objectOf(value, 'rule suggestion')
    rejectSecretFields(record, 'rule suggestion')
    const id = requiredUuid(record, 'id', 'rule suggestion')
    if (expectedId && id.toLowerCase() !== expectedId.toLowerCase()) {
        throw unreadable('rule suggestion')
    }
    const status = requiredText(record, 'status', 'rule suggestion')
    if (!ruleSuggestionStatusSet.has(status)) throw unreadable('rule suggestion status')
    const closedReason = nullableEnum(
        record,
        'closedReason',
        ruleSuggestionClosedReasonSet,
        'rule suggestion closedReason',
        true,
    )
    const allBotsRaw = record.allBots
    if (allBotsRaw !== undefined && typeof allBotsRaw !== 'boolean') {
        throw unreadable('rule suggestion allBots')
    }
    return {
        id,
        messageId: requiredUuid(record, 'messageId', 'rule suggestion'),
        botId: requiredUuid(record, 'botId', 'rule suggestion'),
        sentence: requiredText(record, 'sentence', 'rule suggestion'),
        whatItDoes: requiredText(record, 'whatItDoes', 'rule suggestion'),
        status: status as RuleSuggestionStatus,
        ruleId: nullableUuid(record, 'ruleId', 'rule suggestion ruleId', true),
        closedReason: closedReason as RuleSuggestionClosedReason | null,
        allBots: allBotsRaw === true,
    }
}

/**
 * Projects a `rule.suggested` run-event payload into ids only.
 * Returns null if the payload is malformed or contains secret-like keys.
 */
export function readRuleSuggestionNotice(value: unknown): RuleSuggestionNotice | null {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null
    const record = value as Record<string, unknown>
    for (const name of Object.keys(record)) {
        if (secretField.test(name)) return null
    }
    const suggestionId = record.suggestionId
    const messageId = record.messageId
    if (
        typeof suggestionId !== 'string' ||
        !isUuid(suggestionId) ||
        typeof messageId !== 'string' ||
        !isUuid(messageId)
    ) {
        return null
    }
    return { suggestionId, messageId }
}

function readOutreachApproval(value: unknown): OutreachApproval {
    const record = objectOf(value, 'outreach approval')
    rejectSecretFields(record, 'outreach approval')
    const toolCallId = requiredUuid(record, 'toolCallId', 'outreach approval')
    const state = requiredText(record, 'state', 'outreach approval')
    if (!outreachApprovalStateSet.has(state)) throw unreadable('outreach approval state')
    const rawArgs = record.arguments
    if (rawArgs !== undefined && rawArgs !== null && typeof rawArgs !== 'string') {
        throw unreadable('outreach approval arguments')
    }
    return {
        toolCallId,
        state: state as OutreachApprovalState,
        arguments: typeof rawArgs === 'string' ? rawArgs : null,
    }
}

function rejectSecretFields(record: Record<string, unknown>, what: string) {
    for (const name of Object.keys(record)) {
        if (secretField.test(name)) throw unreadable(what)
    }
}

function uuidArg(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !isUuid(value)) throw new ChatCardProblem(missing)
    return value
}

export function isUuid(value: string): boolean {
    return uuidPattern.test(value) && value !== emptyId
}

function objectOf(value: unknown, what: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(what)
    return value as Record<string, unknown>
}

function requiredText(record: Record<string, unknown>, name: string, what: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value.trim()) throw unreadable(`${what} ${name}`)
    return value
}

function requiredUuid(record: Record<string, unknown>, name: string, what: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !isUuid(value)) throw unreadable(`${what} ${name}`)
    return value
}

function nullableUuid(
    record: Record<string, unknown>,
    name: string,
    what: string,
    optional = false,
): string | null {
    const value = record[name]
    if (value === null || (optional && value === undefined)) return null
    if (typeof value !== 'string' || !isUuid(value)) throw unreadable(what)
    return value
}

function nullableEnum(
    record: Record<string, unknown>,
    name: string,
    allowed: ReadonlySet<string>,
    what: string,
    optional = false,
): string | null {
    const value = record[name]
    if (value === null || (optional && value === undefined)) return null
    if (typeof value !== 'string' || !allowed.has(value)) throw unreadable(what)
    return value
}

function unreadable(field: string): ChatCardProblem {
    return new ChatCardProblem(`The server’s ${field} could not be read.`)
}
