// Contract v1 files library: one entry per series the caller may read.

import type { StoredFile } from './client.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class LibraryProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'LibraryProblem'
    }
}

export type LibraryEntry = {
    file: StoredFile
    versionCount: number
    threadId: string
    messageId: string
    inMainConversation: boolean
    botId: string
    botName: string
    fromBot: boolean
    sharedAt: string
}

export type LibraryPage = { entries: LibraryEntry[]; next: string | null }

export type FileVersion = {
    fileId: string
    version: number
    size: number
    sha256: string
    sharedAt: string
    messageId: string | null
}

export function readLibraryPage(value: unknown): LibraryPage {
    const record = objectOf(value, 'files')
    if (!Array.isArray(record.entries)) throw unreadable('entries')
    const next = record.next
    if (next != null && typeof next !== 'string') throw unreadable('next')
    return { entries: record.entries.map(readLibraryEntry), next: next ?? null }
}

export function readLibraryEntry(value: unknown): LibraryEntry {
    const record = objectOf(value, 'file entry')
    if (typeof record.fromBot !== 'boolean') throw unreadable('fromBot')
    if (typeof record.inMainConversation !== 'boolean') throw unreadable('inMainConversation')
    if (typeof record.sharedAt !== 'string' || !record.sharedAt) throw unreadable('sharedAt')
    if (typeof record.botName !== 'string' || !record.botName) throw unreadable('botName')
    const versionCount = whole(record.versionCount)
    if (versionCount == null || versionCount < 1) throw unreadable('versionCount')
    return {
        file: readFile(record.file),
        versionCount,
        threadId: idOf(record.threadId, 'threadId'),
        messageId: idOf(record.messageId, 'messageId'),
        inMainConversation: record.inMainConversation,
        botId: idOf(record.botId, 'botId'),
        botName: record.botName,
        fromBot: record.fromBot,
        sharedAt: record.sharedAt,
    }
}

export function readVersions(value: unknown): FileVersion[] {
    if (!Array.isArray(value)) throw unreadable('versions')
    return value.map(readVersion)
}

function readVersion(value: unknown): FileVersion {
    const record = objectOf(value, 'version')
    const version = whole(record.version)
    const size = whole(record.size)
    if (version == null || version < 1) throw unreadable('version')
    if (size == null || size < 0) throw unreadable('size')
    if (typeof record.sha256 !== 'string' || !record.sha256) throw unreadable('sha256')
    if (typeof record.sharedAt !== 'string' || !record.sharedAt) throw unreadable('sharedAt')
    const messageId = record.messageId == null ? null : idOf(record.messageId, 'messageId')
    return {
        fileId: idOf(record.fileId, 'fileId'),
        version,
        size,
        sha256: record.sha256,
        sharedAt: record.sharedAt,
        messageId,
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

function unreadable(field: string): LibraryProblem {
    return new LibraryProblem(`The server’s ${field} could not be read.`)
}
