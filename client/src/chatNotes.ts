import { validId } from './agentCards.ts'
import type { Message } from './client.ts'

export type ChatNote = { call: string; action: 'save' | 'change' | 'remove'; text: string; undone?: boolean }
export type NoteApproval = { text: string; before?: string; remove: boolean }

function operation(name: string) {
    switch (name.replace('_', '.')) {
        case 'memory.save': return 'save'
        case 'memory.change': return 'change'
        case 'memory.forget': return 'remove'
    }
}

// The waiting list has the tool arguments only. The chat has the exact revision under review.
export function reviewInChat(call: { botId: string; toolName: string }, spaceId: string) {
    return call.botId === spaceId && !!operation(call.toolName)
}

export function noteApproval(name: string, value: unknown): NoteApproval | undefined {
    const action = operation(name)
    if (!action || !value || typeof value !== 'object') return
    const { text, before } = value as Record<string, unknown>
    if (typeof text !== 'string' || (action !== 'save' && typeof before !== 'string')) return
    return { text, before: typeof before === 'string' ? before : undefined, remove: action === 'remove' }
}

export function noteChange(call: string, name: string, value: unknown): ChatNote | undefined {
    if (!validId(call) || !value || typeof value !== 'object') return
    const { action, text, undone } = value as Record<string, unknown>
    const expected = operation(name)
    if (!expected || expected !== action || !text || typeof text !== 'string') return
    return { call, action: expected, text, ...(undone === true ? { undone } : {}) }
}

export const noteTitles = { save: 'Saved to About you', change: 'Changed in About you', remove: 'Removed from About you' }

export function noteAnswers(remove: boolean) {
    return { yes: remove ? 'Remove' : 'Save', always: 'Always allow', no: remove ? 'Keep it' : 'Don’t save' }
}

export function attachNotes(messages: Message[], raw: unknown[]) {
    const calls = new Map<string, { message: Message; name: string; index: number }>()
    for (const [i, row] of raw.entries()) {
        const message = messages[i]
        const { parts } = row as { parts?: unknown[] }
        if (message.withheld || !Array.isArray(parts)) continue
        let tool = 0
        for (const part of parts) {
            if (!part || typeof part !== 'object') continue
            const item = part as Record<string, unknown>
            if (typeof item.toolCallId !== 'string') continue
            if (item?.kind === 'tool_call' && message.role === 'assistant' && typeof item.toolName === 'string') {
                if (operation(item.toolName)) calls.set(item.toolCallId, { message, name: item.toolName, index: tool })
                tool++
            }
            // A committed change can outlive the run that would have written its tool result.
            if (typeof item.result !== 'string' || !(
                (item.kind === 'tool_result' && message.role === 'tool') ||
                (item.kind === 'tool_call' && message.role === 'assistant')
            )) continue
            const source = calls.get(item.toolCallId)
            if (!source || source.message.runId !== message.runId) continue
            try {
                const note = noteChange(item.toolCallId, source.name, JSON.parse(item.result)?.aboutYou)
                if (note) {
                    source.message.chatNotes = [...source.message.chatNotes ?? [], note]
                    source.message.tools[source.index] = ''
                    calls.delete(item.toolCallId)
                }
            } catch {
                // A result that cannot be read keeps its ordinary tool label.
            }
        }
    }
    for (const m of messages) if (m.chatNotes) m.tools = m.tools.filter(Boolean)
}
