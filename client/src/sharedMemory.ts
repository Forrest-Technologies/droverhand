// Contract v1 notes a person writes once for every bot of theirs in a space, and the notes proposed from
// a text. Note text goes in request bodies only: never in an address, on the device or in a log.

import { botIdOf, MemoryProblem, objectOf, readNote, unreadable, type Note } from './memory.ts'

export type SharedMemory = { notes: Note[]; used: number; limit: number; savesChatNotesWithoutAsking?: boolean }
/** `limit` is the most characters one note may hold, or absent when the server sets none. */
export type Proposal = { candidates: { text: string; fits: boolean }[]; limit?: number }
export type Kept = { saved: Note[]; refused: { text: string; reason: string }[] }
export type NotesText = { text: string; markdown: boolean }

/** The notes every bot is given, or the id of the one bot whose notes these are. */
export const everyBot = 'shared'

export function targetOf(args: Record<string, unknown>): string {
    return args.target === everyBot ? everyBot : botIdOf({ bot: args.target })
}

export function readSharedMemory(value: unknown): SharedMemory {
    const record = objectOf(value, 'notes')
    if (!Array.isArray(record.notes)) throw unreadable('notes')
    return {
        ...(typeof record.savesChatNotesWithoutAsking === 'boolean' ? { savesChatNotesWithoutAsking: record.savesChatNotesWithoutAsking } : {}),
        notes: record.notes.map(readNote), used: count(record.used, 'used'), limit: count(record.limit, 'limit') }
}

export function readProposal(value: unknown): Proposal {
    const record = objectOf(value, 'proposed notes')
    if (!Array.isArray(record.candidates)) throw unreadable('proposed notes')
    const candidates = record.candidates.map(item => {
        const { text, fits } = objectOf(item, 'proposed notes')
        if (typeof text !== 'string' || typeof fits !== 'boolean') throw unreadable('proposed notes')
        return { text, fits }
    })
    return record.maxNoteCharacters == null ? { candidates } : { candidates, limit: count(record.maxNoteCharacters, 'proposed notes') }
}

export function readKept(value: unknown): Kept {
    const record = objectOf(value, 'saved notes')
    if (!Array.isArray(record.saved) || !Array.isArray(record.refused)) throw unreadable('saved notes')
    return {
        saved: record.saved.map(readNote),
        refused: record.refused.map(item => {
            const { text, reason } = objectOf(item, 'saved notes')
            if (typeof text !== 'string' || typeof reason !== 'string') throw unreadable('saved notes')
            return { text, reason }
        }),
    }
}

export function textsOf(args: Record<string, unknown>): string[] {
    if (!Array.isArray(args.texts) || !args.texts.length || args.texts.some(text => typeof text !== 'string')) {
        throw new MemoryProblem('Choose at least one note.')
    }
    return args.texts as string[]
}

function count(value: unknown, name: string): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw unreadable(name)
    return value
}
