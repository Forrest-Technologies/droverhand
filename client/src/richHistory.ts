import { decode, readCard, record, validId, type AgentCard } from './agentCards.ts'
import type { History, Message, Thread } from './client.ts'

export type Work = { run: string; bot: string; thread: string }
export type Handoff = {
    step?: 'request' | 'reply'
    peer?: string
    started?: { seq: number; at?: string }
    ended?: { seq: number; at?: string }
    task: string
    outcome: string
    answer?: string
    cut?: boolean
    from?: string
    bot?: string
    target?: Work
    // Correlate only with the stored call or the parent run's delegation event.
    source?: { run: string; call: string }
}

export function workTarget(run: unknown, bot: unknown, thread: unknown): Work | undefined {
    if (validId(run) && validId(bot) && validId(thread)) return { run, bot, thread }
}

export function isCard(name: unknown) {
    return name === 'conversation.show' || name === 'conversation_show'
}

export function isHandoff(name: unknown) {
    return name === 'delegate' || name === 'message_bot' || name === 'ask_bot_to_look_up'
}

function noteFor(value: unknown, thread: Thread): Handoff | undefined {
    const { childRunId, fromBotId, fromBotName, toBotId, delegationThreadId, task, outcome, answer, answerCut } = record(value)
    const target = workTarget(childRunId, toBotId, delegationThreadId)
    if (!target || target.thread === thread.id || target.bot !== thread.botId ||
        !validId(fromBotId) || typeof fromBotName !== 'string' || !fromBotName.trim() ||
        typeof task !== 'string' || !task.trim() || typeof outcome !== 'string' ||
        !['done', 'failed', 'stopped', 'waiting'].includes(outcome) ||
        (answer != null && typeof answer !== 'string')) return
    return { task, from: fromBotName, outcome, target, answer: answer || undefined, cut: answerCut === true }
}

// Python follows a handoff with its plain-text rendering for older clients. Keep unrelated text.
function plainNote(note: Handoff) {
    const state = note.outcome === 'done' ? 'Done.' : note.outcome === 'failed' ? 'The handoff failed.'
        : note.outcome === 'stopped' ? 'The handoff was stopped.' : 'The handoff is waiting.'
    const answer = note.answer ? '\nAnswer: ' + note.answer + (note.cut ? ' (cut at the stored limit)' : '') : ''
    return note.from + ' asked: ' + note.task + '\n' + state + answer
}

export function outgoing(args: unknown, result: unknown, outcome: string): Handoff | undefined {
    const given = record(decode(args))
    const { bot_id, message_id } = given
    const task = given.task ?? given.question
    if (typeof task !== 'string' || !task.trim()) return
    const reply = decode(result)
    // The stored result of a mention is quoted context for the next model turn.
    // Display just the quoted answer in the card, as the live summary does.
    if (typeof reply === 'string' && validId(message_id)) {
        const bot = validId(bot_id) ? bot_id : undefined
        if (reply.startsWith('[Bot mention did not run]')) {
            const reason = decode(reply.split('\nReason: ').at(1))
            return { task, outcome, bot, answer: typeof reason === 'string' ? reason : undefined }
        }
        const answer = /\nAnswer: ("(?:[^"\\]|\\.)*")( \(cut at the stored limit\))?$/.exec(reply)
        if (!answer) return { task, outcome, bot }
        return { task, outcome, bot,
            ...(answer[2] && { cut: true }), answer: answer[1].slice(1, -1).replace(/\\(["\\])/g, '$1') }
    }
    // A lookup's answer comes with its source around it.
    const { error, answer } = record(reply)
    return { task, outcome, bot: validId(bot_id) ? bot_id : undefined,
        answer: [reply, answer, error].find(words => typeof words === 'string') }
}

export function answerId(parts: unknown[]) {
    const answers = parts.filter(part => record(part).kind === 'answer')
    const call = record(record(answers[0]).answer).toolCallId
    const plain = parts.every(part => record(part).kind === 'text' || record(part).kind === 'answer')
    if (answers.length === 1 && validId(call) && plain)
        return call
}

function cardTarget(messages: Message[], index: number): Message {
    const source = messages[index]
    if (!validId(source.runId)) return source
    let target = source
    for (let next = index + 1; next < messages.length; next++) {
        const candidate = messages[next]
        if (candidate.role === 'user') break
        if (candidate.role !== 'assistant' || candidate.runId !== source.runId) continue
        if (candidate.withheld || candidate.pending) continue
        if (candidate.text || candidate.files.length || candidate.links?.length) target = candidate
    }
    return target
}

export function attachCards(thread: Thread, messages: Message[], raw: unknown[]) {
    const results = new Map<string, { run?: string; index: number; part: Record<string, unknown> }>()
    const seen = new Set<string>()
    const duplicates = new Set<string>()
    const rows = raw.map((item, index) => {
        const { threadId, parts } = record(item)
        if (threadId != null && threadId !== thread.id) throw new Error('The conversation changed. Reload it.')
        const message = messages[index]
        const row = Array.isArray(parts) && threadId === thread.id && !message.withheld ? parts.map(record) : []
        for (const part of row) {
            const id = part.toolCallId
            if (!validId(id)) continue
            if (message.role === 'tool' && part.kind === 'tool_result') {
                if (results.has(id)) duplicates.add(id)
                results.set(id, { run: message.runId, index, part })
            }
            if (message.role === 'assistant' && part.kind === 'tool_call') {
                if (seen.has(id)) duplicates.add(id)
                seen.add(id)
            }
        }
        return row
    })
    rows.forEach((parts, index) => {
        const message = messages[index]
        if (message.role !== 'assistant') return
        for (const part of parts) {
            if (part.kind === 'handoff') {
                const note = noteFor(part.handoff, thread)
                if (note) {
                    message.handoffs ??= []
                    if (message.text === plainNote(note)) message.text = ''
                    message.handoffs.push(part.separateRequest === true
                        ? { ...note, task: '', step: 'reply' } : note)
                }
                continue
            }
            const { toolName, toolCallId } = part
            if (part.kind !== 'tool_call' || !validId(toolCallId) || duplicates.has(toolCallId) ||
                (!isCard(toolName) && !isHandoff(toolName))) continue
            if (part.separateRequest === true && isHandoff(toolName)) {
                const at = message.tools.indexOf(toolName)
                if (at >= 0) message.tools.splice(at, 1)
                message.toolCalls = message.toolCalls?.filter(call => call.id !== toolCallId)
                continue
            }
            const result = results.get(toolCallId)
            if (result && (result.run !== message.runId || result.index <= index)) continue
            if (isCard(toolName)) {
                if (!result) continue
                const card = result.part.isError === false ? readCard(toolCallId, result.part.result) :
                    { toolCallId, title: 'The bot couldn’t show this card.', content: { kind: 'fallback' as const } }
                const target = cardTarget(messages, index)
                target.cards ??= []
                target.cards.push(card)
            } else {
                if (!validId(message.runId)) continue
                const outcome = result ? result.part.isError ? 'failed' : 'done' :
                    thread.activeRunId === message.runId ? 'running' : 'unknown'
                const work = outgoing(part.arguments, result?.part.result, outcome)
                if (!work) continue
                work.source = { run: message.runId, call: toolCallId }
                message.handoffs ??= []
                message.handoffs.push(work)
            }
            const position = message.tools.findIndex(name => name === toolName)
            if (position >= 0) message.tools.splice(position, 1)
        }
    })
}

export function answerState(messages: Message[], source: Message, card: AgentCard, older: boolean) {
    if (messages.some(m => m.answerTo === card.toolCallId)) return 'Answered'
    if (!source.owned || source.withheld || source.pending || !validId(source.runId)) return 'Read only'
    if (older) return 'Open the latest messages to answer.'
    // A reply to a sibling from the same run leaves its other questions open.
    const index = messages.indexOf(source)
    if (index < 0 || messages.slice(index + 1).some(m => m.role === 'user' &&
        (!m.answerTo || !messages.some(row => row.runId === source.runId &&
            row.cards?.some(item => item.toolCallId === m.answerTo))))) return 'Conversation moved on'
}

export const waitingForReply = 'Waiting for the reply to finish'

/** Cards still drawn in the live footer: deferred message cards, then live tool cards not yet in history. */
export function liveCards(
    tools: { toolCallId: string; card?: AgentCard }[] | undefined,
    messages: Message[],
    deferred: AgentCard[],
) {
    const seen = new Set(deferred.map((card) => card.toolCallId))
    const held = new Set(messages.flatMap((message) => message.cards?.map((card) => card.toolCallId) ?? []))
    const cards = [...deferred]
    for (const tool of tools ?? []) {
        if (!tool.card || seen.has(tool.card.toolCallId) || held.has(tool.card.toolCallId)) continue
        cards.push(tool.card)
        seen.add(tool.card.toolCallId)
    }
    return cards
}

/** Keep a live card under the reply. Hold it until that reply has started, unless the run has ended. */
export function showLiveCards(run: string | undefined, liveText: string, cards: AgentCard[]) {
    return cards.length > 0 && (!!liveText || !run)
}

export function checkWork(target: Work, history: History) {
    const { summary, messages } = history
    if (summary.id !== target.thread || summary.botId !== target.bot || summary.isMain ||
        messages.some(message => message.runId !== target.run))
        throw new Error('This work is unavailable.')
    return history
}
