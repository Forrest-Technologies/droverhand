import type { Signal } from './client'

// Collapse bursts into one inbox read and only invalidate the open conversation
// when the server points at it. A dropped feed has no replay.
export function changes(signals: Signal[], thread?: string) {
    let inbox = false,
        history = false
    const messages = new Set<string>()
    for (const signal of signals) {
        if (signal.kind === 'reconnected') {
            inbox = true
            history = !!thread
            break
        }
        if (signal.kind === 'message.changed') {
            if (thread && signal.threadId === thread && signal.messageId) messages.add(signal.messageId)
            continue
        }
        if (!['thread.changed', 'thread.seen', 'run.finished', 'approval.waiting'].includes(signal.kind))
            continue
        inbox = true
        if (thread && thread === signal.threadId && signal.kind !== 'thread.seen') history = true
    }
    return { inbox, history, reactions: history ? [] : [...messages] }
}
