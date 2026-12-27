import type { Message } from './client.ts'
import { layOutJson } from './syntax.ts'

/** One tool call a reply made, with what the bot sent and what came back, both as the server wrote them. */
export type ToolCall = {
    id: string
    name: string
    /** The words the conversation shows for the call. */
    label: string
    arguments?: string
    result?: string
    failed?: boolean
}

/** Past this many characters a detail shows its start, and Copy still takes all of it. */
export const detailLimit = 20_000

function partsOf(row: unknown): Record<string, unknown>[] {
    const parts = row && typeof row === 'object' ? (row as { parts?: unknown }).parts : undefined
    return Array.isArray(parts) ? parts.map((part) => (part && typeof part === 'object' ? part as Record<string, unknown> : {})) : []
}

/**
 * Gives each call shown as a plain line the result its run recorded. A call that became a card, a lookup,
 * a note, a saved skill or a handoff is drawn by that piece instead, so it keeps no details here.
 */
export function attachToolResults(messages: Message[], raw: unknown[]) {
    const results = new Map<string, { run?: string; result?: string; failed: boolean }>()
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'tool') return
        for (const part of partsOf(row)) {
            if (part.kind !== 'tool_result' || typeof part.toolCallId !== 'string') continue
            results.set(part.toolCallId, {
                run: message.runId,
                result: typeof part.result === 'string' ? part.result : undefined,
                failed: part.isError === true,
            })
        }
    })
    const drawnElsewhere = new Set<string>()
    for (const message of messages) {
        message.cards?.forEach((card) => drawnElsewhere.add(card.toolCallId))
        message.lookups?.forEach((lookup) => drawnElsewhere.add(lookup.toolCallId))
        message.skillAnswers?.forEach((answer) => drawnElsewhere.add(answer.toolCallId))
        message.chatNotes?.forEach((note) => drawnElsewhere.add(note.call))
        message.handoffs?.forEach((handoff) => handoff.source && drawnElsewhere.add(handoff.source.call))
    }
    for (const message of messages) {
        if (!message.toolCalls) continue
        message.toolCalls = message.toolCalls
            .filter((call) => !drawnElsewhere.has(call.id))
            .map((call) => {
                const answer = results.get(call.id)
                if (!answer || answer.run !== message.runId) return call
                return { ...call, result: answer.result, failed: answer.failed }
            })
    }
}

/** The calls behind a message's tool lines, in the same order, or nothing when they no longer line up. */
export function shownCalls(message: Message): ToolCall[] | undefined {
    const calls = message.toolCalls
    if (!calls || calls.length !== message.tools.length) return
    return calls.every((call, index) => call.label === message.tools[index]) ? calls : undefined
}

/** JSON is laid out with one value per line, every value kept as written. Text that holds one string shows the string. */
export function readable(text: string): { text: string; language: string } {
    try {
        const value: unknown = JSON.parse(text)
        if (typeof value === 'string') return { text: value, language: 'text' }
        return { text: layOutJson(text), language: 'json' }
    } catch {
        return { text, language: 'text' }
    }
}
