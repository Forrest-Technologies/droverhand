import type { Signal, Thread } from './client'

// History may be busy with another reply when the inbox gets the new title.
export function inboxTitle(open: Thread | undefined, list: Thread[]) {
    if (!open?.isYours) return open
    const row = list.find(t => t.id === open.id)
    return row?.title && row.title !== open.title ? { ...open, title: row.title } : open
}

// Navigation invalidates actions and alerts, but a new title still belongs
// in the sidebar. Keep the current rows, their order and all other fields.
export function sidebarTitles(rows: Thread[], list: Thread[]) {
    const titles = new Map(list.filter(t => t.isYours && t.title).map(t => [t.id, t.title]))
    return rows.map(row => {
        const title = row.isYours && titles.get(row.id)
        return title && title !== row.title ? { ...row, title } : row
    })
}

// A newer inbox response owns a personal chat's title, and an empty pre-send
// placeholder never clears a title that already arrived.
export function mergeThreadTitle(
    incoming: Thread,
    started: number | undefined,
    inbox: { number: number; list: Thread[] } | undefined,
    existing?: Thread,
) {
    if (!incoming.isYours) return incoming
    if (inbox && started !== undefined && inbox.number > started) {
        const fresh = inboxTitle(incoming, inbox.list)
        if (fresh) return fresh
    }
    if (!incoming.title) {
        const fromInbox = inbox ? inboxTitle(incoming, inbox.list) : undefined
        if (fromInbox?.title) return fromInbox
        if (existing?.id === incoming.id && existing.title) return { ...incoming, title: existing.title }
    }
    return incoming
}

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
