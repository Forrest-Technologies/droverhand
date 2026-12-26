// The only text that can offer a settings change is the person's own, in a private conversation.
import { isUuid } from './attachmentBounds.ts'
import type { Message } from './client'
import type { BotInitiative, InitiativeChanges } from './botInitiative'

export type ActivityView = 'open' | 'activity' | 'quiet'
export type Source = { label: string; threadId: string | null; messageId: string | null }
export type TrackedItem = {
    id: string; title: string; kind: string; state: string; due: string | null; nextCheckAt: string | null
    noticedBy: string | null; sources: Source[]
}
export type Line = {
    id: string; at: string; kind: string; reason: string; bot: string | null
    costs: { currency: string; amount: number; unpriced: boolean }[]
    items: TrackedItem[]; dreamId: string | null; messageId: string | null; threadId: string | null
}
export type LeadActivity = { items: TrackedItem[]; activity: Line[] }

function invalid(): never { throw new Error('Couldn’t read your lead’s activity. Try again.') }
function record(value: unknown) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid()
    return value as Record<string, unknown>
}
function list<T>(value: unknown, read: (row: Record<string, unknown>) => T) {
    return Array.isArray(value) ? value.map(item => read(record(item))) : invalid()
}
function text(value: unknown) { return typeof value === 'string' && value.trim() ? value : invalid() }
function id(value: unknown) { return typeof value === 'string' && isUuid(value) ? value : invalid() }
function at(value: unknown) { return Number.isFinite(Date.parse(text(value))) ? text(value) : invalid() }
function optional(value: unknown, read: (v: unknown) => string) { return value === null ? null : read(value) }
function item(row: Record<string, unknown>): TrackedItem {
    return {
        id: id(row.id), title: text(row.title), kind: text(row.kind), state: text(row.state),
        due: optional(row.due, at), nextCheckAt: optional(row.nextCheckAt, at), noticedBy: optional(row.noticedBy, text),
        sources: list(row.sources, source => ({
            label: text(source.label), threadId: optional(source.threadId, id), messageId: optional(source.messageId, id),
        })),
    }
}
export function readActivity(value: unknown): LeadActivity {
    const result = record(value)
    return {
        items: list(result.items, item),
        activity: list(result.activity, line => ({
            id: id(line.id), at: at(line.at), kind: text(line.kind), reason: text(line.reason), bot: optional(line.bot, text),
            costs: list(line.costs, cost => {
                if (typeof cost.amount !== 'number' || !Number.isFinite(cost.amount) || typeof cost.unpriced !== 'boolean') return invalid()
                return { currency: text(cost.currency), amount: cost.amount, unpriced: cost.unpriced }
            }),
            items: list(line.items, item), dreamId: optional(line.dreamId, id),
            messageId: optional(line.messageId, id), threadId: optional(line.threadId, id),
        })),
    }
}

export function activityQuery(args: Record<string, unknown>) {
    const view = args.view ?? 'activity'
    if (view !== 'open' && view !== 'quiet' && view !== 'activity') return invalid()
    if (args.message === undefined) return '?view=' + view
    if (view !== 'activity') return invalid()
    return '?messageId=' + id(args.message)
}

export type Suggestion = { kind: 'mute'; topic: string } | { kind: 'morning' } | { kind: 'less' }
export function suggestion(message: Message, shared: boolean): Suggestion | undefined {
    if (shared || message.role !== 'user' || !message.owned || message.edited || message.pending || message.scheduled ||
        message.withheld || message.quote || message.pageQuote || message.files.length) return
    const words = message.text.trim().replace(/[.!]+$/, '')
    if (/^(?:please )?only in the morning$/i.test(words)) return { kind: 'morning' }
    if (/^(?:please )?less of this$/i.test(words)) return { kind: 'less' }
    const topic = /^(?:please )?stop (?:telling|reminding) me about (.{1,100})$/i.exec(words)?.[1].trim()
    if (topic) return { kind: 'mute', topic }
}
export function propose(intent: Exclude<Suggestion, { kind: 'less' }>, settings: BotInitiative): InitiativeChanges | undefined {
    if (intent.kind === 'morning') {
        if (settings.kinds.morningOnly) return
        return { kinds: { morningBrief: true, morningOnly: true } }
    }
    if (settings.mutedTopics.some(t => t.toLowerCase() === intent.topic.toLowerCase())) return
    return { mutedTopics: [...settings.mutedTopics, intent.topic] }
}
