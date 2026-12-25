// Conversation drafts and uploaded attachment references. Bytes, tickets, and
// file handles never enter this store. Scope is origin, user, space, and thread.

import { empty, encode, type Attachment, type Parts, type Quoted } from './parts.ts'
import type { Message } from './client.ts'
import { readMarks, references } from './composerReferences.ts'
import type { LocalScope } from './localScope.ts'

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
    read(scope: LocalScope, kind: string, stamp?: number): Promise<string | null>
    write(scope: LocalScope, kind: string, text: string, stamp?: number): Promise<void>
}

export function createConversationDraft(store: DraftStore) {
    const tails = new Map<string, Promise<void>>()

    async function readDraft(scope: LocalScope, stamp?: number): Promise<string | null> {
        return locked(scope, async () => {
            const raw = await store.read(scope, draftKind, stamp)
            return raw && raw.length > 0 ? raw : null
        })
    }

    async function writeDraft(scope: LocalScope, text: string, stamp?: number): Promise<void> {
        await locked(scope, () => store.write(scope, draftKind, text, stamp))
    }

    async function readParts(scope: LocalScope, stamp?: number): Promise<string | null> {
        return locked(scope, async () => {
            const raw = await store.read(scope, partsKind, stamp)
            if (!raw) return null
            const parts = safeParts(raw)
            const text = encode(parts)
            return text || null
        })
    }

    async function writeParts(scope: LocalScope, text: string, stamp?: number): Promise<void> {
        await locked(scope, async () => {
            if (text.length === 0) {
                await store.write(scope, partsKind, '', stamp)
                return
            }
            await store.write(scope, partsKind, encode(requireParts(text)), stamp)
        })
    }

    async function addFile(scope: LocalScope, file: Attachment, stamp?: number): Promise<void> {
        await locked(scope, async () => {
            const current = safeParts(await store.read(scope, partsKind, stamp))
            if (current.files.some((item) => item.id === file.id)) return
            const next = { ...current, files: [...current.files, referenceOf(file)] }
            await store.write(scope, partsKind, encode(next), stamp)
        })
    }

    async function removeFile(scope: LocalScope, fileId: string, stamp?: number): Promise<void> {
        await locked(scope, async () => {
            const current = safeParts(await store.read(scope, partsKind, stamp))
            const files = current.files.filter((item) => item.id !== fileId)
            if (files.length === current.files.length) return
            await store.write(scope, partsKind, encode({ ...current, files }), stamp)
        })
    }

    async function readSend(scope: LocalScope, stamp?: number): Promise<SendMark | null> {
        return locked(scope, async () => parseSend(await store.read(scope, sendKind, stamp)))
    }

    async function writeSend(scope: LocalScope, mark: SendMark, stamp?: number): Promise<void> {
        await locked(scope, () => store.write(scope, sendKind, JSON.stringify(mark), stamp))
    }

    async function clearSend(scope: LocalScope, stamp?: number): Promise<void> {
        await locked(scope, () => store.write(scope, sendKind, '', stamp))
    }

    async function clearAccepted(
        scope: LocalScope,
        text: string,
        fileIds: string[],
        quoteId?: string,
        stamp?: number,
        refs?: References,
    ): Promise<void> {
        await locked(scope, async () => {
            const draft = await store.read(scope, draftKind, stamp)
            const parts = safeParts(await store.read(scope, partsKind, stamp))
            const same = draft === text && identity(references(parts.skills ?? [])) === identity(refs)
            if (same) await store.write(scope, draftKind, '', stamp)
            const kept = remainingParts(parts, fileIds, quoteId)
            if (!same && parts.skills) kept.skills = parts.skills
            await store.write(scope, partsKind, encode(kept), stamp)
            await store.write(scope, sendKind, '', stamp)
        })
    }

    async function locked<T>(scope: LocalScope, work: () => Promise<T>): Promise<T> {
        const key = scopeKey(scope)
        const previous = tails.get(key) ?? Promise.resolve()
        let release = () => {}
        const gate = new Promise<void>((resolve) => {
            release = resolve
        })
        const tail = previous.catch(() => {}).then(() => gate)
        tails.set(key, tail)
        await previous.catch(() => {})
        try {
            return await work()
        } finally {
            release()
            if (tails.get(key) === tail) tails.delete(key)
        }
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
    const skills = readMarks(record.skills)
    if (skills.length) parts.skills = skills
    const quote = quoteReference(record.quote)
    if (quote) parts.quote = quote
    if (record.quote != null && !quote) throw new Error('The saved attachment list could not be read.')
    return parts
}

type References = ReturnType<typeof references>

function identity(refs: References = []) {
    return refs.map(ref => [ref.kind, ref.id, ref.start, ref.length].join(':')).join(',')
}

export function sendDigest(text: string, fileIds: string[], quoteId?: string, refs?: References): string {
    if (refs?.length) text = content(text, refs)
    return `${fileIds.join(',')}\n${quoteId ?? ''}\n${text.length}\n${hash(text)}`
}

export function matchingSend(
    messages: Message[],
    mark: SendMark,
    text: string,
    fileIds: string[],
    quoteId?: string,
    refs?: References,
): Message | undefined {
    if (mark.digest !== sendDigest(text, fileIds, quoteId, refs)) return undefined
    for (let index = messages.length - 1; index >= 0; index -= 1) {
        const message = messages[index]
        if (!sameOwnedSend(message, text, fileIds, quoteId, refs)) continue
        const created = Date.parse(message.createdAt)
        if (!Number.isFinite(created) || created < mark.startedAt) continue
        return message
    }
    return undefined
}

/** True when history has the same send but the date or run cannot prove it. */
export function uncertainSend(
    messages: Message[],
    mark: SendMark,
    text: string,
    fileIds: string[],
    quoteId?: string,
    refs?: References,
): boolean {
    if (mark.digest !== sendDigest(text, fileIds, quoteId, refs)) return false
    for (const message of messages) {
        if (!sameOwnedSend(message, text, fileIds, quoteId, refs)) continue
        const created = Date.parse(message.createdAt)
        if (!Number.isFinite(created)) return true
        if (created >= mark.startedAt && !message.runId) return true
    }
    return false
}

function remainingParts(parts: Parts, fileIds: string[], quoteId?: string): Parts {
    const sent = new Set(fileIds)
    const next: Parts = { files: parts.files.filter((file) => !sent.has(file.id)) }
    if (parts.quote && parts.quote.id !== (quoteId ?? '')) next.quote = parts.quote
    return next
}

// The server resolves the current label by id. A rename can change every later offset.
function content(text: string, refs: References = []) {
    if (!refs.length) return text
    let cursor = 0
    const pieces = refs.map(ref => {
        const before = text.slice(cursor, ref.start)
        cursor = ref.start + ref.length
        return [before, ref.kind, ref.id]
    })
    return JSON.stringify([pieces, text.slice(cursor)])
}

export function sameOwnedSend(message: Message, text: string, fileIds: string[], quoteId?: string, refs?: References): boolean {
    if (!message.owned || message.role !== 'user') return false
    if ((message.skills?.length ?? 0) !== (refs?.length ?? 0)) return false
    if (content(message.text, references(message.skills ?? [])) !== content(text, refs)) return false
    const wanted = [...fileIds].sort().join(',')
    if (message.files.map((file) => file.id).sort().join(',') !== wanted) return false
    return (message.quote?.id ?? '') === (quoteId ?? '')
}

function scopeKey(scope: LocalScope): string {
    return `${scope.origin}\0${scope.userId}\0${scope.spaceId}\0${scope.threadId}`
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
