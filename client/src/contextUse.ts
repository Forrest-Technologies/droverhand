// What filled the bot's context on the last run of a conversation, and what the meter says about it.

import { ConversationProblem } from './conversation.ts'

export type ContextUse = {
    tokens: number
    parts: { part: string; tokens: number }[]
    ring?: { contextSize: number; percent: number }
}

const partNames: Record<string, string> = {
    instructions: 'Instructions',
    spaceInstructions: 'Space instructions for every bot',
    outputStyle: 'Your reply style',
    tools: 'Tools',
    notesAndSkills: 'Notes and skills',
    summary: 'Running summary',
    messages: 'Recent messages',
}

export function readContext(value: unknown): ContextUse {
    const record = recordOf(value)
    if (!Array.isArray(record.parts)) throw unreadable()
    const use: ContextUse = {
        tokens: whole(record.tokens),
        parts: record.parts.map(item => {
            const { part, tokens } = recordOf(item)
            if (typeof part !== 'string' || !part) throw unreadable()
            return { part, tokens: whole(tokens) }
        }),
    }
    if (record.ring != null) {
        const ring = recordOf(record.ring)
        use.ring = { contextSize: whole(ring.contextSize), percent: whole(ring.percent) }
    }
    return use
}

export function readShortened(value: unknown): { more: boolean } {
    const { more } = recordOf(value)
    if (typeof more !== 'boolean') throw unreadable()
    return { more }
}

/** The rows of the panel. A part this client does not know is counted as something else, so the rows still add up. */
export function contextRows(use: ContextUse): { name: string; tokens: number; share: string }[] {
    const known = use.parts.filter(item => item.tokens && partNames[item.part])
    const other = use.parts.reduce((sum, item) => sum + (partNames[item.part] ? 0 : item.tokens), 0)
    return [...known.map(item => ({ name: partNames[item.part], tokens: item.tokens })),
        ...(other ? [{ name: 'Everything else', tokens: other }] : [])]
        .map(row => ({ ...row, share: shareOf(row.tokens, use.tokens) }))
}

function shareOf(tokens: number, total: number): string {
    const percent = total ? tokens / total * 100 : 0
    return percent > 0 && percent < 1 ? 'Under 1%' : Math.round(percent) + '%'
}

export function contextTotal(use: ContextUse): string {
    return use.ring
        ? `${use.tokens.toLocaleString()} of ${use.ring.contextSize.toLocaleString()} tokens`
        : `${use.tokens.toLocaleString()} tokens`
}

export const shortenedPart = 'This conversation is shortened in part. Press Shorten now again to go on from there.'
export const shortenedAll = 'This conversation is shortened. The numbers change with the next reply.'

function recordOf(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function whole(value: unknown): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw unreadable()
    return value
}

function unreadable() {
    return new ConversationProblem('What fills this conversation could not be read.')
}
