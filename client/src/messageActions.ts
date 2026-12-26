import type { Message } from './client'

export const reactions = [
    ['love', 'Love', '❤️'],
    ['good', 'Good', '👍'],
    ['bad', 'Bad', '👎'],
    ['laugh', 'Laugh', '😂'],
    ['emphasis', 'Emphasize', '‼️'],
    ['question', 'Question', '❓'],
] as const

export function quoteDraft(m: Message) {
    if (m.withheld || m.pending || !m.excerpt?.trim() || !(m.role === 'user' || m.role === 'assistant'))
        return
    return { id: m.id, text: m.excerpt }
}

export function quoteTarget(messages: Message[], id: string) {
    const original = messages.find((row) => row.id === id)
    if (original && !original.withheld && !original.pending) return 'current'
    if (messages.some((row) => row.versions?.includes(id))) return 'earlier'
    return 'missing'
}

export function canCopy(m: Message) {
    return !m.pending && !m.withheld && (m.role === 'user' || m.role === 'assistant') && !!m.text?.trim()
}

export function actions(m: Message, messages: Message[], run?: string) {
    const mine = m.owned && !m.withheld
    const asked = m.role === 'user'
    const reply = m.role === 'assistant'
    const index = messages.findIndex((v) => v.id === m.id)
    const ending =
        !m.runId || !messages.slice(index + 1).some((v) => v.role === 'assistant' && v.runId === m.runId)
    const prior = messages.slice(0, index).some((v) => v.role === 'user' && !v.pending)
    const version = m.versions?.indexOf(m.id) ?? -1
    const free = !run && !messages.some((row) => row.pending)
    const selectable = free && !m.pending && !m.withheld && version >= 0
    return {
        remove: index >= 0 && mine && (reply || asked) && (free || m.pending),
        fork:
            index >= 0 &&
            !m.pending &&
            !m.withheld &&
            (asked || reply) &&
            (!run || messages.slice(index).some((v) => v.role === 'user' && !v.pending)),
        react: !m.pending && !m.withheld && (asked || reply),
        resend: mine && asked && free && !m.pending,
        regenerate: mine && reply && free && prior && !!m.text && !m.scheduled,
        rewrite: mine && !!m.text && (asked ? m.pending : reply && free && ending && !m.tools.length),
        steer:
            mine && asked && m.pending && !m.steers && !m.scheduled && !!run && m.steerableRunId === run,
        previous: selectable ? m.versions?.[version - 1] : undefined,
        next: selectable ? m.versions?.[version + 1] : undefined,
        number: version + 1,
    }
}

export type Removed = { ids: string[]; undoUntil?: string | null }
export type UndoTurn = { message: string; until: number }
export function undoOffer(message: string, removed: Removed, now: number): UndoTurn | undefined {
    const until = Date.parse(removed.undoUntil || '')
    if (!removed.ids.includes(message) || !Number.isFinite(until) || until <= now) return
    return { message, until }
}
