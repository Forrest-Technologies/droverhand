// Conversation drafts and uploaded attachment references. Bytes, tickets, and
// file handles never enter this store. Scope is origin, user, space, and thread.

import { empty, encode, type Attachment, type Parts, type Quoted } from './parts.ts'
import type { Message } from './client.ts'

export const draftKind = 'draft'
export const partsKind = 'parts'
export const sendKind = 'send'

export type SendMark = {
    digest: string
    startedAt: number
    fileIds: string[]
    quoteId?: string
}

export type DraftStore = {
    read(threadId: string, kind: string): Promise<string | null>
    write(threadId: string, kind: string, text: string): Promise<void>
}

export function createConversationDraft(store: DraftStore) {
    async function readDraft(threadId: string): Promise<string | null> {
        const raw = await store.read(threadId, draftKind)
        return raw && raw.length > 0 ? raw : null
    }

    async function writeDraft(threadId: string, text: string): Promise<void> {
        await store.write(threadId, draftKind, text)
    }

    async function readParts(threadId: string): Promise<string | null> {
        const raw = await store.read(threadId, partsKind)
        if (!raw) return null
        const parts = safeParts(raw)
        const text = encode(parts)
        return text || null
    }

    async function writeParts(threadId: string, text: string): Promise<void> {
        if (text.length === 0) {
            await store.write(threadId, partsKind, '')
            return
        }
        await store.write(threadId, partsKind, encode(requireParts(text)))
    }

    async function addFile(threadId: string, file: Attachment): Promise<void> {
        const current = safeParts(await store.read(threadId, partsKind))
        if (current.files.some((item) => item.id === file.id)) return
        const next = { ...current, files: [...current.files, referenceOf(file)] }
        await store.write(threadId, partsKind, encode(next))
    }

    async function removeFile(threadId: string, fileId: string): Promise<void> {
        const current = safeParts(await store.read(threadId, partsKind))
        const files = current.files.filter((item) => item.id !== fileId)
        if (files.length === current.files.length) return
        await store.write(threadId, partsKind, encode({ ...current, files }))
    }

    async function readSend(threadId: string): Promise<SendMark | null> {
        return parseSend(await store.read(threadId, sendKind))
    }

    async function writeSend(threadId: string, mark: SendMark): Promise<void> {
        await store.write(threadId, sendKind, JSON.stringify(mark))
    }

    async function clearSend(threadId: string): Promise<void> {
        await store.write(threadId, sendKind, '')
    }

    async function clearAccepted(threadId: string, text: string, fileIds: string[]): Promise<void> {
        const draft = await readDraft(threadId)
        const parts = safeParts(await store.read(threadId, partsKind))
        const filesMatch =
            fileIds.length === parts.files.length && fileIds.every((id) => parts.files.some((file) => file.id === id))
        if ((!draft || draft === text) && (fileIds.length === 0 || filesMatch || parts.files.length === 0)) {
            await store.write(threadId, draftKind, '')
            await store.write(threadId, partsKind, '')
        }
        await store.write(threadId, sendKind, '')
    }

    return { readDraft, writeDraft, readParts, writeParts, addFile, removeFile, readSend, writeSend, clearSend, clearAccepted }
}

export function safeParts(raw: string | null): Parts {
    if (!raw) return empty
    try {
        return requireParts(raw)
    } catch {
        return empty
    }
}

export function requireParts(raw: string): Parts {
    let value: unknown
    try {
        value = JSON.parse(raw) as unknown
    } catch {
        throw new Error('The saved attachment list could not be read.')
    }
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('The saved attachment list could not be read.')
    }
    const record = value as Record<string, unknown>
    if (!Array.isArray(record.files)) throw new Error('The saved attachment list could not be read.')
    const files: Attachment[] = []
    const seen = new Set<string>()
    for (const item of record.files) {
        const file = fileReference(item)
        if (!file || seen.has(file.id)) continue
        seen.add(file.id)
        files.push(file)
    }
    const parts: Parts = { files }
    const quote = quoteReference(record.quote)
    if (quote) parts.quote = quote
    if (record.quote != null && !quote) throw new Error('The saved attachment list could not be read.')
    return parts
}

export function sendDigest(text: string, fileIds: string[], quoteId?: string): string {
    return `${fileIds.join(',')}\n${quoteId ?? ''}\n${text.length}\n${hash(text)}`
}

export function matchingSend(messages: Message[], mark: SendMark, text: string, fileIds: string[], quoteId?: string): Message | undefined {
    if (mark.digest !== sendDigest(text, fileIds, quoteId)) return undefined
    const wanted = [...fileIds].sort().join(',')
    for (let index = messages.length - 1; index >= 0; index -= 1) {
        const message = messages[index]
        if (!message.owned || message.role !== 'user') continue
        const created = Date.parse(message.createdAt)
        if (Number.isFinite(created) && created + 300_000 < mark.startedAt) continue
        if (message.text !== text) continue
        if (message.files.map((file) => file.id).sort().join(',') !== wanted) continue
        if ((message.quote?.id ?? '') !== (quoteId ?? '')) continue
        return message
    }
    return undefined
}

function fileReference(value: unknown): Attachment | null {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null
    const item = value as Record<string, unknown>
    if (typeof item.id !== 'string' || !item.id) return null
    if (typeof item.name !== 'string') return null
    if (typeof item.size !== 'number' || !Number.isSafeInteger(item.size) || item.size < 0) return null
    return referenceOf({
        id: item.id,
        name: item.name,
        size: item.size,
        contentType: typeof item.contentType === 'string' ? item.contentType : undefined,
        kind: typeof item.kind === 'string' ? item.kind : undefined,
        width: whole(item.width),
        height: whole(item.height),
        caption: typeof item.caption === 'string' ? item.caption : undefined,
    })
}

function referenceOf(file: Attachment): Attachment {
    const next: Attachment = { id: file.id, name: file.name, size: file.size }
    if (file.contentType) next.contentType = file.contentType
    if (file.kind) next.kind = file.kind
    if (file.width) next.width = file.width
    if (file.height) next.height = file.height
    if (file.caption) next.caption = file.caption
    return next
}

function quoteReference(value: unknown): Quoted | undefined {
    if (value == null) return undefined
    if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
    const item = value as Record<string, unknown>
    if (typeof item.id !== 'string' || !item.id || typeof item.text !== 'string') return undefined
    return { id: item.id, text: item.text }
}

function parseSend(raw: string | null): SendMark | null {
    if (!raw) return null
    try {
        const value = JSON.parse(raw) as unknown
        if (!value || typeof value !== 'object' || Array.isArray(value)) return null
        const record = value as Record<string, unknown>
        if (typeof record.digest !== 'string' || !record.digest) return null
        if (typeof record.startedAt !== 'number' || !Number.isSafeInteger(record.startedAt) || record.startedAt < 0) return null
        if (!Array.isArray(record.fileIds) || !record.fileIds.every((item) => typeof item === 'string' && item)) return null
        const mark: SendMark = { digest: record.digest, startedAt: record.startedAt, fileIds: record.fileIds }
        if (typeof record.quoteId === 'string' && record.quoteId) mark.quoteId = record.quoteId
        return mark
    } catch {
        return null
    }
}

function whole(value: unknown): number | undefined {
    return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : undefined
}

function hash(text: string): string {
    let value = 2166136261
    for (let index = 0; index < text.length; index += 1) {
        value ^= text.charCodeAt(index)
        value = Math.imul(value, 16777619)
    }
    return (value >>> 0).toString(16)
}
