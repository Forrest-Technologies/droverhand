// Contract v1 personal memory notes: project BotMemoryResponse into the Memory screen shape.
// Paths use the session space. Ids in the request must be UUIDs. The undo token is opaque.

import type { Memory, Note, Origin, Receipt } from './records.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class MemoryProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'MemoryProblem'
    }
}

export type { Memory, Note, Origin, Receipt }

export function botIdOf(args: Record<string, unknown>): string {
    const value = args.bot
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new MemoryProblem('Choose a bot of this space.')
    }
    return value
}

export function noteIdOf(args: Record<string, unknown>): string {
    const value = args.note
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new MemoryProblem('Choose a note of this bot.')
    }
    return value
}

export function noteTextOf(args: Record<string, unknown>): string {
    if (typeof args.text !== 'string') throw new MemoryProblem('Write the note first.')
    return args.text
}

export function forgetTextOf(args: Record<string, unknown>): string {
    if (typeof args.text !== 'string') throw new MemoryProblem('The note to forget is missing its text.')
    return args.text
}

export function undoOf(args: Record<string, unknown>): string {
    if (typeof args.undo !== 'string' || !args.undo) {
        throw new MemoryProblem('This note can no longer be put back. Undo lasts ten minutes; write the note again to keep it.')
    }
    return args.undo
}

export function readMemory(value: unknown): Memory {
    const record = objectOf(value, 'memory')
    if (typeof record.enabled !== 'boolean') throw unreadable('enabled')
    if (typeof record.nearlyFull !== 'boolean') throw unreadable('nearlyFull')
    if (!Array.isArray(record.notes)) throw unreadable('notes')
    const memory: Memory = {
        enabled: record.enabled,
        nearlyFull: record.nearlyFull,
        notes: record.notes.map(readNote),
    }
    if (typeof record.allowanceCharacters === 'number') memory.allowance = record.allowanceCharacters
    // An older server does not say, and then the choice is not offered.
    if (typeof record.keptPrivate === 'boolean') memory.keptPrivate = record.keptPrivate
    return memory
}

export function readNote(value: unknown): Note {
    const record = objectOf(value, 'note')
    if (typeof record.id !== 'string' || !uuidPattern.test(record.id) || record.id === emptyId) {
        throw unreadable('id')
    }
    if (typeof record.text !== 'string') throw unreadable('text')
    if (record.writtenBy !== 'bot' && record.writtenBy !== 'person') throw unreadable('writtenBy')
    if (typeof record.changedAt !== 'string' || !record.changedAt) throw unreadable('changedAt')
    const note: Note = {
        id: record.id,
        text: record.text,
        writtenBy: record.writtenBy,
        changedAt: record.changedAt,
    }
    const origin = readOrigin(record.origin)
    if (origin) note.origin = origin
    if (record.tainted === true) note.tainted = true
    if (typeof record.given === 'boolean') note.given = record.given
    return note
}

export function readReceipt(value: unknown): Receipt {
    const record = objectOf(value, 'receipt')
    if (typeof record.id !== 'string' || !uuidPattern.test(record.id) || record.id === emptyId) {
        throw unreadable('id')
    }
    if (typeof record.undo !== 'string' || !record.undo) throw unreadable('undo')
    if (typeof record.undoUntil !== 'string' || !record.undoUntil) throw unreadable('undoUntil')
    return { id: record.id, undo: record.undo, undoUntil: record.undoUntil }
}

function readOrigin(value: unknown): Origin | undefined {
    if (value == null) return undefined
    const record = objectOf(value, 'origin')
    if (typeof record.threadId !== 'string' || !uuidPattern.test(record.threadId) || record.threadId === emptyId) {
        throw unreadable('origin')
    }
    if (typeof record.messageId !== 'string' || !uuidPattern.test(record.messageId) || record.messageId === emptyId) {
        throw unreadable('origin')
    }
    return { threadId: record.threadId, messageId: record.messageId }
}

export function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

export function unreadable(field: string): MemoryProblem {
    return new MemoryProblem(`The server’s ${field} could not be read.`)
}
