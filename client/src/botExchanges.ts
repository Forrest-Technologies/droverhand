import { record, validId } from './agentCards.ts'
import type { Activity, Message, Thread } from './client.ts'
import { workTarget, type Handoff } from './richHistory.ts'

/** The server orders entries at the same position. Pending sends stay below placed work. */
export function mergeExchanges(thread: Thread, messages: Message[], raw: unknown[], entries: unknown) {
    if (!Array.isArray(entries) || !entries.length) return messages
    const result: Message[] = []
    const seen = new Set(messages.map(m => m.id))
    let index = 0
    for (const value of entries) {
        const { id, parentRunId, toolCallId, fromBotId, toBotId, childRunId, delegationThreadId, incoming,
            peerName, reply, createdAt, afterPosition, text, cut, outcome } = record(value)
        const target = workTarget(childRunId, toBotId, delegationThreadId)
        if (!target || target.thread === thread.id || !validId(parentRunId) || !validId(toolCallId) ||
            !validId(fromBotId) || !validId(id) || id !== (reply ? toolCallId : childRunId) ||
            typeof incoming !== 'boolean' || typeof reply !== 'boolean' || (incoming && reply) ||
            (incoming ? toBotId : fromBotId) !== thread.botId || fromBotId === toBotId ||
            typeof peerName !== 'string' || !peerName.trim() || typeof text !== 'string' ||
            typeof createdAt !== 'string' || !Number.isFinite(Date.parse(createdAt)) ||
            typeof afterPosition !== 'number' || !Number.isSafeInteger(afterPosition) || afterPosition < 0 ||
            typeof outcome !== 'string' || !['running', 'waiting', 'done', 'failed', 'stopped'].includes(outcome))
            throw new Error('The bot exchange could not be read. Reload this chat.')
        if (seen.has(id)) continue
        seen.add(id)
        while (index < messages.length && !messages[index].pending && Number(record(raw[index]).position) <= afterPosition)
            result.push(messages[index++])
        const handoff: Handoff = {
            step: reply ? 'reply' : 'request', target, outcome, peer: peerName, cut: cut === true,
            source: { run: parentRunId, call: toolCallId }, bot: target.bot,
            from: incoming ? peerName : undefined, task: reply ? '' : text, answer: reply ? text : undefined,
        }
        result.push({ id, createdAt, role: 'exchange', text: '', handoffs: [handoff], files: [], tools: [],
            pending: false, owned: false, steers: false, edited: false, scheduled: false })
    }
    return result.concat(messages.slice(index))
}

/** SSE can overtake either history read. Match each half separately and preserve event order across calls. */
export function liveExchanges(run: string, tools: Activity['tools'], messages: Message[]) {
    const held = new Set<string>()
    for (const m of messages) for (const work of m.handoffs ?? []) {
        if (work.source?.run !== run) continue
        if (work.step !== 'reply') held.add(work.source.call + 'request')
        if (work.step === 'reply' || (!work.step && work.outcome !== 'running')) held.add(work.source.call + 'reply')
    }
    const rows: { item: Handoff; at?: string; seq: number; key: string }[] = []
    for (const { handoff, toolName, toolCallId: call } of tools) {
        if (!handoff || (toolName !== 'delegate' && toolName !== 'message_bot')) continue
        for (const step of ['request', 'reply'] as const) {
            const event = step === 'request' ? handoff.started : handoff.ended
            if (!event || held.has(call + step)) continue
            rows.push({ item: { ...handoff, step, source: { run, call } }, ...event, key: call + step })
        }
    }
    return rows.sort((a, b) => a.seq - b.seq)
}

export function exchangeTitle(work: Handoff, name: string) {
    if (work.step === 'request') return work.from ? name + ' asked' : 'Asked ' + name
    if (work.outcome === 'failed') return work.from ? 'Couldn’t reply to ' + name : name + ' couldn’t reply'
    if (work.outcome === 'stopped') return work.from ? 'Stopped work for ' + name : name + ' stopped'
    return work.from ? 'Replied to ' + name : name + ' replied'
}
