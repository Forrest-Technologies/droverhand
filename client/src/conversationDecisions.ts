import type { BotInitiative, WatchedSource } from './botInitiative.ts'
import type { Message, Request, Thread } from './client.ts'
import type { OutreachCard, OutreachFeedback, RuleSuggestion } from './chatCards.ts'
import { deviceZone } from './routineSchedule.ts'

export type Decision =
    | { action: 'feedback'; feedback: OutreachFeedback | null }
    | { action: 'dismiss'; stopReminding: boolean }
    | { action: 'approve'; approve: boolean }
    | { action: 'open' }
    | { action: 'initiativeOff' }
    | ({ action: 'watch' } & WatchedSource)
    | { action: 'decline' }
    | { action: 'add'; allBots: boolean }

export type DecisionResult =
    | { thread: Thread }
    | { suggestion: RuleSuggestion }
    | { outreach: OutreachCard }
    | { reload: true }

export function suggestionFor(message: Message, thread: Thread) {
    const rule = message.suggestion
    if (
        message.role === 'user' &&
        message.owned &&
        !message.withheld &&
        rule?.messageId === message.id &&
        rule.botId === thread.botId
    )
        return rule
}

export function outreachFor(message: Message) {
    if (message.role === 'assistant' && !message.withheld) return message.outreach
}

const failures = {
    feedback: 'Couldn’t save your feedback. Try again.',
    dismiss: 'Couldn’t dismiss this reminder. Try again.',
    open: 'Couldn’t open the side chat. Reload the conversation.',
    initiativeOff: 'Couldn’t turn off background work. Try again.',
    watch: 'Couldn’t save your choice. Try again.',
    approve: 'Couldn’t confirm the decision. Check the draft before trying again.',
    add: 'Couldn’t add the rule. Review the suggestion and try again.',
    decline: 'Couldn’t decline the suggestion. Try again.',
}

export function decisionFailure(intent: Decision, error: unknown) {
    const status = (error as { status?: number })?.status
    if (status === 403) return 'You no longer have permission to do that.'
    if (status === 404 || status === 409) return 'This request has changed. Check the conversation.'
    return failures[intent.action]
}

const stale = 'This message has changed. Reload the conversation.'

export async function decide(
    request: Request,
    thread: Thread,
    message: Message,
    intent: Decision,
): Promise<DecisionResult> {
    if (intent.action === 'add' || intent.action === 'decline') {
        const rule = suggestionFor(message, thread)
        if (!rule || (rule.status !== 'waiting' && !(rule.status === 'declined' && intent.action === 'add')))
            throw new Error(stale)
        const suggestion = await request<RuleSuggestion>('answerRuleSuggestion', {
            suggestion: rule.id,
            answer: intent.action === 'add' ? 'yes' : 'no',
            allBots: intent.action === 'add' && intent.allBots,
        })
        if (
            suggestion.id !== rule.id ||
            suggestion.messageId !== message.id ||
            suggestion.botId !== rule.botId ||
            suggestion.status === 'waiting'
        )
            throw new Error(stale)
        return { suggestion }
    }
    const card = outreachFor(message)
    if (!card || card.state !== 'sent') throw new Error(stale)
    if (intent.action === 'approve' || intent.action === 'open') {
        if (card.kind !== 'draft_ready' || card.approval?.state !== 'pending') throw new Error(stale)
        if (intent.action === 'open') {
            if (!card.draftThreadId) throw new Error(stale)
            const draft = await request<Thread>('thread', { thread: card.draftThreadId })
            if (
                draft.id !== card.draftThreadId ||
                draft.botId !== thread.botId ||
                draft.isMain ||
                draft.isShared
            )
                throw new Error(stale)
            return { thread: draft }
        }
        await request('answer', { call: card.approval.toolCallId, approve: intent.approve })
        // The decision returns a run. Only message history can confirm the outcome.
        return { reload: true }
    }
    if (intent.action === 'initiativeOff') {
        if (!card.introduction?.on) throw new Error(stale)
        const saved = await request<BotInitiative>('setBotInitiative', {
            timeZone: deviceZone(),
            changes: { level: 'off' },
        })
        return { outreach: { ...card, introduction: { on: saved.level !== 'off' } } }
    }
    if (intent.action === 'watch') {
        if (!card.watching?.some(source => source.kind === intent.kind)) throw new Error(stale)
        const { watched } = await request<BotInitiative>('watchSource', {
            timeZone: deviceZone(),
            kind: intent.kind,
            on: intent.on,
        })
        const kinds = card.watching.map(source => source.kind)
        return { outreach: { ...card, watching: watched.filter(source => kinds.includes(source.kind)) } }
    }
    if (intent.action === 'dismiss' && card.kind !== 'open_loop') throw new Error(stale)
    const target = { thread: thread.id, message: message.id }
    const outreach =
        intent.action === 'feedback'
            ? await request<OutreachCard>('giveOutreachFeedback', { ...target, feedback: intent.feedback })
            : await request<OutreachCard>('dismissOutreach', {
                  ...target,
                  stopReminding: intent.stopReminding,
              })
    if (outreach.kind !== card.kind || outreach.draftThreadId !== card.draftThreadId) throw new Error(stale)
    return { outreach }
}

// Keep reaction changes and newer history. Outreach writes omit the draft approval.
export function applyDecision(current: Message, source: Message, result: DecisionResult): Message {
    if (current.id !== source.id) return current
    if ('suggestion' in result && current.suggestion === source.suggestion)
        return { ...current, suggestion: result.suggestion }
    if ('outreach' in result && current.outreach === source.outreach)
        return { ...current, outreach: { ...result.outreach, approval: current.outreach?.approval ?? null } }
    return current
}

export type PlacedSuggestion = {
    source: Message
    rule: RuleSuggestion
    /** True when the card sits below the bot's reply rather than touching the user message directly. */
    moved: boolean
}

/**
 * Places each rule suggestion below the bot's reply to that turn (or in the live footer while
 * the turn is still streaming) so cards never sit awkwardly above the bot's latest message.
 */
export function placeSuggestions(rows: Message[], thread: Thread, activeRun?: string) {
    const after = new Map<string, PlacedSuggestion[]>()
    const end: PlacedSuggestion[] = []
    for (let i = 0; i < rows.length; i++) {
        const source = rows[i]
        const rule = suggestionFor(source, thread)
        if (!rule) continue
        let lastReply: Message | undefined
        let hasLaterUser = false
        for (let j = i + 1; j < rows.length; j++) {
            const candidate = rows[j]
            if (candidate.role === 'user') {
                hasLaterUser = true
                break
            }
            if (candidate.role === 'assistant') lastReply = candidate
        }
        if (activeRun && !hasLaterUser) {
            end.push({ source, rule, moved: true })
        } else if (lastReply) {
            const list = after.get(lastReply.id) ?? []
            list.push({ source, rule, moved: true })
            after.set(lastReply.id, list)
        } else {
            const list = after.get(source.id) ?? []
            list.push({ source, rule, moved: false })
            after.set(source.id, list)
        }
    }
    return { after, end }
}

// A notice contains ids only. Keep cards only when the current history still authorizes them.
export function refreshDecisions(rows: Message[], history: Message[]) {
    const byId = new Map(history.map((message) => [message.id, message]))
    return rows.map((row) => {
        const fresh = byId.get(row.id)
        const suggestion = fresh?.owned && !fresh.withheld ? fresh.suggestion : undefined
        const outreach = fresh && outreachFor(fresh)
        if (!suggestion && !row.suggestion && !outreach && !row.outreach) return row
        return { ...row, suggestion, outreach }
    })
}
