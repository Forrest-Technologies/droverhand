// Contract v1 exchanged files: project ExchangedFileResponse into the Bot records Files list.
// Preview text and other unused file fields stay off the screen. The server already bounds the list.

import type { StoredFile } from './client.ts'
import type { Exchange } from './records.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

/** Matches FileService.MaxExchangedFiles: the newest files the server will return. */
export const exchangedFileLimit = 200

export class ExchangeProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ExchangeProblem'
    }
}

export type { Exchange }

export function botIdOf(args: Record<string, unknown>): string {
    const value = args.bot
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ExchangeProblem('Choose a bot of this space.')
    }
    return value
}

export function readExchanges(value: unknown): Exchange[] {
    if (!Array.isArray(value)) throw unreadable('exchanges')
    return value.slice(0, exchangedFileLimit).map(readExchange)
}

export function readExchange(value: unknown): Exchange {
    const record = objectOf(value, 'exchange')
    if (typeof record.fromBot !== 'boolean') throw unreadable('fromBot')
    if (typeof record.inMainConversation !== 'boolean') throw unreadable('inMainConversation')
    if (typeof record.sharedAt !== 'string' || !record.sharedAt) throw unreadable('sharedAt')
    return {
        file: readFile(record.file),
        threadId: idOf(record.threadId, 'threadId'),
        messageId: idOf(record.messageId, 'messageId'),
        fromBot: record.fromBot,
        inMainConversation: record.inMainConversation,
        sharedAt: record.sharedAt,
    }
}

function readFile(value: unknown): StoredFile {
    const record = objectOf(value, 'file')
    const file: StoredFile = {
        id: idOf(record.id, 'id'),
        name: text(record, 'name'),
        size: whole(record.size) ?? 0,
        contentType: typeof record.contentType === 'string' ? record.contentType : '',
        kind: typeof record.kind === 'string' ? record.kind : '',
    }
    const width = whole(record.width)
    const height = whole(record.height)
    if (width != null) file.width = width
    if (height != null) file.height = height
    if (typeof record.caption === 'string' && record.caption) file.caption = record.caption
    return file
}

function idOf(value: unknown, field: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable(field)
    return value
}

function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function whole(value: unknown): number | null {
    if (typeof value === 'number' && Number.isFinite(value)) return value
    if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value)
    return null
}

function unreadable(field: string): ExchangeProblem {
    return new ExchangeProblem(`The server’s ${field} could not be read.`)
}
