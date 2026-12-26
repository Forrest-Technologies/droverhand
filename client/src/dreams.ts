// At night a bot tidies its notes and its plan for one person. The person sees each change, and applies,
// discards or undoes them. Everything the bot wrote is shown as text.

import type { BotPlanList } from './botInitiative.ts'
import { ApiError } from './http.ts'
import { lists } from './initiativeDraft.ts'

export const dreamKinds = ['retired', 'merged', 'reworded', 'added', 'linked'] as const
export type DreamKind = typeof dreamKinds[number]
export type DreamEntry = { text: string; due: string | null }
export type DreamSource = { threadId: string; messageId: string }
export type DreamChange = {
    kind: DreamKind
    /** The plan's list, or null for a note. */
    list: BotPlanList | null
    before: DreamEntry[]
    after: DreamEntry | null
    /** The message a new entry came from, while it can still be opened. */
    source: DreamSource | null
}
export type Dream = {
    id: string
    status: 'waiting' | 'applied' | 'discarded' | 'undone' | 'closed'
    line: string
    changes: DreamChange[]
    leftOut: number
    kept: number
    unchanged: number
    tainted: boolean
    canUndo: boolean
    undoUntil: string | null
    createdAt: string
}

export const kindTitles: Record<DreamKind, string> = {
    retired: 'Retired', merged: 'Merged', reworded: 'Reworded', added: 'New', linked: 'Linked',
}

/** Where an entry is kept, as the bot's records name it. */
export function placeOf({ list }: DreamChange) {
    return list ? lists[list] : 'Notes'
}

/** What came of the changes. Nothing while they wait. */
export function dreamOutcome({ status }: Dream) {
    switch (status) {
        case 'applied': return 'Applied'
        case 'discarded': return 'Discarded'
        case 'undone': return 'Changes undone'
        case 'closed': return 'Closed'
    }
}

/** What edits since the dream did to its changes. An edit always stays. */
export function editedSince({ status, leftOut, kept }: Dream) {
    if (status === 'closed') return 'The notes or the plan changed since.'
    if (kept) return edited(kept, 'stayed')
    if (!leftOut || status !== 'waiting' && status !== 'applied') return ''
    return edited(leftOut, status === 'waiting' ? 'left out' : 'not applied')
}

function edited(count: number, what: string) {
    return count === 1 ? `1 change ${what}, because the entry was edited since.`
        : `${count} changes ${what}, because each entry was edited since.`
}

export function untouched({ unchanged }: Dream) {
    return unchanged === 1 ? '1 other entry stays as it is.' : unchanged ? `${unchanged} other entries stay as they are.` : ''
}

export function readDreams(value: unknown): Dream[] {
    return list(record(value).dreams).map(readDream)
}

export function readDream(value: unknown): Dream {
    const item = record(value)
    return {
        id: words(item.id),
        status: oneOf(item.status, ['waiting', 'applied', 'discarded', 'undone', 'closed']),
        line: words(item.line),
        changes: list(item.changes).map(readChange),
        leftOut: whole(item.leftOut),
        kept: whole(item.kept),
        unchanged: whole(item.unchanged),
        tainted: item.tainted === true,
        canUndo: item.canUndo === true,
        undoUntil: wordsOrNull(item.undoUntil),
        createdAt: words(item.createdAt),
    }
}

function readChange(value: unknown): DreamChange {
    const item = record(value)
    const source = item.source == null ? null : record(item.source)
    return {
        kind: oneOf(item.kind, dreamKinds),
        list: item.list == null ? null : oneOf(item.list, Object.keys(lists) as BotPlanList[]),
        before: list(item.before).map(readEntry),
        after: item.after == null ? null : readEntry(item.after),
        source: source && { threadId: words(source.threadId), messageId: words(source.messageId) },
    }
}

function readEntry(value: unknown): DreamEntry {
    const item = record(value)
    return { text: words(item.text), due: wordsOrNull(item.due) }
}

function record(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function list(value: unknown): unknown[] {
    if (!Array.isArray(value)) throw unreadable()
    return value
}

function words(value: unknown): string {
    if (typeof value !== 'string') throw unreadable()
    return value
}

function wordsOrNull(value: unknown) {
    return value == null ? null : words(value)
}

function whole(value: unknown): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw unreadable()
    return value
}

function oneOf<Word extends string>(value: unknown, choices: readonly Word[]): Word {
    const found = choices.find(choice => choice === value)
    if (!found) throw unreadable()
    return found
}

function unreadable() {
    return new ApiError(0, 'The server’s overnight changes could not be read.')
}
