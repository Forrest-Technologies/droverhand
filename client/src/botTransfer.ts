import { readCharacter } from './character.ts'
// Contract v1 bot file import/export validation, allowlists, bounds, and projections.
// Matches backend/drover/bots/transfer.py and contracts/openapi/v1.json.
// Credentials, grants, sandbox, limits, rules, schedules, voice, and memory never travel.

import type { Bot } from './client.ts'
import type { Sheet } from './poses.ts'
import { isUuid, maxAttachmentNameLength } from './attachmentBounds.ts'

export const botFileVersion = 1
export const botFileMaxBytes = 256 * 1024
export const botFileMaxNameLength = 200
export const botFileMaxInstructionsLength = 32_000
export const botFileMaxDescriptionLength = 2_000
export const botFileMaxSuggestedModelLength = 200

const emptyUuid = '00000000-0000-0000-0000-000000000000'
const handlePattern = /^[a-z0-9](?:[a-z0-9-]{0,98}[a-z0-9])?$/
const allowedBotFileKeys = new Set(['version', 'name', 'instructions', 'description', 'suggestedModel'])

export class BotTransferProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'BotTransferProblem'
    }
}

export type BotFile = {
    version: 1
    name: string
    description: string
    instructions: string
    suggestedModel: string | null
}

export type BotExportReceipt = {
    fileName: string
    botName: string
    receipt: string
}

export type BotImportPreview = {
    reviewId: string
    name: string
    description: string
    instructions: string
    hiddenCharacters: number
    modelConnection: string | null
    model: string | null
    canImport: boolean
    fileName?: string
}

export function encodeUtf8(text: string): Uint8Array {
    const ctor = (globalThis as { TextEncoder?: new () => { encode(input: string): Uint8Array } }).TextEncoder
    if (ctor) return new ctor().encode(text)
    const out: number[] = []
    for (let index = 0; index < text.length; index += 1) {
        let code = text.charCodeAt(index)
        if (code >= 0xd800 && code <= 0xdbff && index + 1 < text.length) {
            const next = text.charCodeAt(index + 1)
            if (next >= 0xdc00 && next <= 0xdfff) {
                code = 0x10000 + ((code - 0xd800) << 10) + (next - 0xdc00)
                index += 1
            }
        }
        if (code < 0x80) {
            out.push(code)
        } else if (code < 0x800) {
            out.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f))
        } else if (code < 0x10000) {
            out.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f))
        } else {
            out.push(
                0xf0 | (code >> 18),
                0x80 | ((code >> 12) & 0x3f),
                0x80 | ((code >> 6) & 0x3f),
                0x80 | (code & 0x3f),
            )
        }
    }
    return new Uint8Array(out)
}

export function utf8ByteLength(text: string): number {
    return encodeUtf8(text).byteLength
}

/** Strict UTF-8 decoding for picked bot files. Binary or invalid byte sequences fail closed. */
export function decodeBotFileBytes(bytes: Uint8Array): string {
    if (bytes.byteLength > botFileMaxBytes) {
        throw new BotTransferProblem('This file is larger than a bot file can be (256 KB).')
    }
    const ctor = (
        globalThis as {
            TextDecoder?: new (label?: string, options?: { fatal?: boolean }) => {
                decode(input?: Uint8Array): string
            }
        }
    ).TextDecoder
    if (ctor) {
        try {
            return new ctor('utf-8', { fatal: true }).decode(bytes)
        } catch {
            throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
        }
    }
    return decodeUtf8Strict(bytes)
}

function decodeUtf8Strict(bytes: Uint8Array): string {
    let out = ''
    for (let index = 0; index < bytes.byteLength; ) {
        const b0 = bytes[index++]!
        if (b0 < 0x80) {
            out += String.fromCharCode(b0)
            continue
        }
        if (b0 >= 0xc2 && b0 <= 0xdf) {
            if (index >= bytes.byteLength) throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            const b1 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80) throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            out += String.fromCharCode(((b0 & 0x1f) << 6) | (b1 & 0x3f))
            continue
        }
        if (b0 >= 0xe0 && b0 <= 0xef) {
            if (index + 1 >= bytes.byteLength) throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            const b1 = bytes[index++]!
            const b2 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80 || (b2 & 0xc0) !== 0x80) {
                throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            }
            const cp = ((b0 & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f)
            if (cp < 0x800 || (cp >= 0xd800 && cp <= 0xdfff)) {
                throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            }
            out += String.fromCharCode(cp)
            continue
        }
        if (b0 >= 0xf0 && b0 <= 0xf4) {
            if (index + 2 >= bytes.byteLength) throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            const b1 = bytes[index++]!
            const b2 = bytes[index++]!
            const b3 = bytes[index++]!
            if ((b1 & 0xc0) !== 0x80 || (b2 & 0xc0) !== 0x80 || (b3 & 0xc0) !== 0x80) {
                throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            }
            const cp = ((b0 & 0x07) << 18) | ((b1 & 0x3f) << 12) | ((b2 & 0x3f) << 6) | (b3 & 0x3f)
            if (cp < 0x10000 || cp > 0x10ffff) {
                throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
            }
            const offset = cp - 0x10000
            out += String.fromCharCode(0xd800 + (offset >> 10), 0xdc00 + (offset & 0x3ff))
            continue
        }
        throw new BotTransferProblem('Choose a valid UTF-8 DroverHand bot file.')
    }
    return out
}

/**
 * Validates raw bot file text before sending it to the server.
 * Refuses oversized payloads, non-JSON, extension files, unknown/secret fields,
 * NUL bytes, and out-of-range fields locally, while returning the exact original text
 * so hidden characters are preserved for server-side review.
 */
export function validateBotFileText(raw: unknown): string {
    if (typeof raw !== 'string' || !raw.trim()) {
        throw new BotTransferProblem('Choose a bot file or paste its text first.')
    }
    if (utf8ByteLength(raw) > botFileMaxBytes) {
        throw new BotTransferProblem('This file is larger than a bot file can be (256 KB).')
    }
    if (raw.includes('\0')) {
        throw new BotTransferProblem('A field contains a null character or exceeds its length limit.')
    }
    let parsed: unknown
    try {
        parsed = JSON.parse(raw) as unknown
    } catch {
        throw new BotTransferProblem('Choose a valid DroverHand bot file.')
    }
    if (!isPlainObject(parsed)) {
        throw new BotTransferProblem('Choose a valid DroverHand bot file.')
    }
    if (looksLikeExtension(parsed)) {
        throw new BotTransferProblem('This looks like an extension file, not a bot file.')
    }
    parseBotFileObject(parsed, 'Choose a valid DroverHand bot file.')
    return raw
}

/** Strictly validates an ExportBot JSON payload from the server. Any extra key fails closed. */
export function readBotFile(value: unknown): BotFile {
    if (!isPlainObject(value)) {
        throw new BotTransferProblem('The server’s bot file could not be read.')
    }
    return parseBotFileObject(value, 'The server’s bot file could not be read.')
}

/** Serializes only the 5 allowlisted BotFile fields as bounded UTF-8 JSON. */
export function serializeBotFile(file: BotFile): { text: string; bytes: Uint8Array } {
    const clean: BotFile = {
        version: botFileVersion,
        name: file.name,
        description: file.description,
        instructions: file.instructions,
        suggestedModel: file.suggestedModel,
    }
    const text = `${JSON.stringify(clean, null, 2)}\n`
    const bytes = encodeUtf8(text)
    if (bytes.byteLength > botFileMaxBytes) {
        throw new BotTransferProblem('This file is larger than a bot file can be (256 KB).')
    }
    return { text, bytes }
}

/** Produces a safe `{handle}.bot.json` download name with no path traversal or control characters. */
export function botExportFileName(handle: unknown, botName: string): string {
    if (typeof handle === 'string') {
        const trimmed = handle.trim().toLowerCase()
        if (handlePattern.test(trimmed)) return `${trimmed}.bot.json`
    }
    const stem = slugifyStem(typeof handle === 'string' && handle.trim() ? handle : botName)
    return `${stem}.bot.json`
}

/** Sanitizes a host-picked filename for preview display without exposing paths or control characters. */
export function safePickedFileName(name: string): string | undefined {
    const base = name.replace(/\\/g, '/').split('/').pop() ?? ''
    const cleaned = base.replace(/[\0-\x1f\x7f]/g, '').trim()
    if (!cleaned || cleaned === '.' || cleaned === '..' || cleaned.includes('..')) return undefined
    if (cleaned.length > maxAttachmentNameLength) return cleaned.slice(0, maxAttachmentNameLength)
    return cleaned
}

/** Validates a PreviewBotImport response and projects only documented fields. */
export function readBotImportPreview(
    value: unknown,
    reviewId: string,
    fileName?: string,
): BotImportPreview {
    if (!isPlainObject(value)) {
        throw new BotTransferProblem('The server’s import preview could not be read.')
    }
    const name = value.name
    const description = value.description
    const instructions = value.instructions
    const hiddenCharacters = value.hiddenCharacters
    const modelConnection = value.modelConnection ?? null
    const model = value.model ?? null
    if (
        typeof name !== 'string' ||
        !name.trim() ||
        typeof description !== 'string' ||
        typeof instructions !== 'string' ||
        typeof hiddenCharacters !== 'number' ||
        !Number.isSafeInteger(hiddenCharacters) ||
        hiddenCharacters < 0 ||
        (modelConnection !== null && typeof modelConnection !== 'string') ||
        (model !== null && typeof model !== 'string')
    ) {
        throw new BotTransferProblem('The server’s import preview could not be read.')
    }
    const cleanConnection = modelConnection && modelConnection.trim() ? modelConnection : null
    const cleanModel = model && model.trim() ? model : null
    const preview: BotImportPreview = {
        reviewId,
        name,
        description,
        instructions,
        hiddenCharacters,
        modelConnection: cleanConnection,
        model: cleanModel,
        canImport: Boolean(cleanConnection && cleanModel),
    }
    if (fileName) preview.fileName = fileName
    return preview
}

/** Validates an ImportBot 201 BotSummary response, requiring a paused bot, and projects it to Bot. */
export function readImportedBot(value: unknown): Bot {
    if (!isPlainObject(value)) {
        throw new BotTransferProblem('The server’s imported bot could not be read.')
    }
    const id = requireUuid(value.id, 'The server’s imported bot could not be read.')
    requireUuid(value.modelConnectionId, 'The server’s imported bot could not be read.')
    const name = requireNonEmptyText(value.name, 'The server’s imported bot could not be read.')
    const handle = requireNonEmptyText(value.handle, 'The server’s imported bot could not be read.')
    const model = requireNonEmptyText(value.model, 'The server’s imported bot could not be read.')
    if (typeof value.instructions !== 'string') {
        throw new BotTransferProblem('The server’s imported bot could not be read.')
    }
    if (value.status !== 'paused') {
        throw new BotTransferProblem('An imported bot must start paused.')
    }
    const parent = value.parentBotId
    if (parent != null && parent !== '' && !isNonZeroUuid(parent)) {
        throw new BotTransferProblem('The server’s imported bot could not be read.')
    }
    const bot: Bot = {
        id,
        name,
        handle,
        status: value.status,
        model,
    }
    if (typeof parent === 'string' && parent) bot.parentBotId = parent
    if (isPlainObject(value.avatar)) {
        const avatar = value.avatar
        const character = readCharacter(avatar.character)
        if (character) bot.character = character
        if (typeof avatar.emoji === 'string' && avatar.emoji) bot.emoji = avatar.emoji
        if (typeof avatar.fileId === 'string' && isNonZeroUuid(avatar.fileId)) bot.fileId = avatar.fileId
        if (typeof avatar.sheetFileId === 'string' && isNonZeroUuid(avatar.sheetFileId)) {
            bot.sheetFileId = avatar.sheetFileId
        }
        if (avatar.liveFace === true) bot.liveFace = true
        const sheet = sheetOf(avatar.sheet)
        if (sheet) bot.sheet = sheet
    }
    return bot
}

function parseBotFileObject(record: Record<string, unknown>, invalidMessage: string): BotFile {
    for (const key of Object.keys(record)) {
        if (!allowedBotFileKeys.has(key)) {
            throw new BotTransferProblem(invalidMessage)
        }
    }
    if (
        typeof record.version !== 'number' ||
        !Number.isInteger(record.version) ||
        typeof record.name !== 'string' ||
        typeof record.instructions !== 'string'
    ) {
        throw new BotTransferProblem(invalidMessage)
    }
    if (record.description !== undefined && typeof record.description !== 'string') {
        throw new BotTransferProblem(invalidMessage)
    }
    if (
        record.suggestedModel !== undefined &&
        record.suggestedModel !== null &&
        typeof record.suggestedModel !== 'string'
    ) {
        throw new BotTransferProblem(invalidMessage)
    }
    const name = record.name.trim()
    if (record.version !== botFileVersion || name.length < 1 || name.length > botFileMaxNameLength) {
        throw new BotTransferProblem('Choose a version 1 bot file with a name of up to 200 characters.')
    }
    const description = record.description ?? ''
    const instructions = record.instructions
    const suggestedModel = record.suggestedModel ?? null
    const checked: Array<[string, number]> = [
        [name, botFileMaxNameLength],
        [instructions, botFileMaxInstructionsLength],
        [description, botFileMaxDescriptionLength],
        [suggestedModel ?? '', botFileMaxSuggestedModelLength],
    ]
    for (const [text, limit] of checked) {
        if (text.includes('\0') || text.length > limit) {
            throw new BotTransferProblem('A field contains a null character or exceeds its length limit.')
        }
    }
    return {
        version: botFileVersion,
        name,
        description,
        instructions,
        suggestedModel,
    }
}

function looksLikeExtension(record: Record<string, unknown>): boolean {
    return (
        record.version === 2 &&
        typeof record.id === 'string' &&
        Array.isArray(record.contents)
    )
}

function slugifyStem(raw: string): string {
    const cleaned = raw
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, 100)
        .replace(/-+$/g, '')
    return cleaned || 'bot'
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

function isNonZeroUuid(value: unknown): value is string {
    return typeof value === 'string' && isUuid(value) && value !== emptyUuid
}

function requireUuid(value: unknown, message: string): string {
    if (!isNonZeroUuid(value)) throw new BotTransferProblem(message)
    return value
}

function requireNonEmptyText(value: unknown, message: string): string {
    if (typeof value !== 'string' || !value) throw new BotTransferProblem(message)
    return value
}

function sheetOf(value: unknown): Sheet | undefined {
    if (!isPlainObject(value)) return undefined
    if (
        typeof value.frameWidth !== 'number' ||
        typeof value.frameHeight !== 'number' ||
        !isPlainObject(value.states)
    ) {
        return undefined
    }
    return value as Sheet
}
