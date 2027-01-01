// Decisions the chat attachment handler can make before a byte is sent, and the
// mapping from a v1 file payload back to the shapes Chat.tsx and FilePreview.tsx
// already render. The server inspects bytes again on upload.

import { decodeBase64 } from './call/frames.ts'

export const attachmentReadBytes = 64 * 1024
export const maxImagePixels = 32_000_000
export const maxAttachmentNameLength = 200
export const maxPreviewCharacters = 32_768
const maxNativeImageBytes = 1024 * 1024

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const grantPattern = /^[0-9a-f]{64}$/

const imageTypes = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp'])
const textLikeTypes = new Set(['application/json', 'application/xml', 'application/yaml'])
const documentTypes = new Set([
    'application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
])

export type AttachmentRules = {
    maxFileBytes: number
    maxFilesPerMessage: number
    modelReadsImages: boolean
    hasSandbox: boolean
}

export type StoredAttachment = {
    id: string
    name: string
    size: number
    contentType: string
    kind: string
    width?: number
    height?: number
    caption?: string
}

export type AttachmentRefusal = { problem: string; refusal?: string }

export const pictureRefusal = "This bot can't read pictures. It needs a chat image reader or a model that can see images."
export const pictureRefusalNeedsAdmin =
    'A space administrator needs to choose a chat image reader or a model that can see images.'

export type AttachmentCheck = {
    name: string
    size: number
    count: number
    contentType?: string
    width?: number
    height?: number
    rules: AttachmentRules
}

export type DeclaredKind = 'image' | 'text' | 'document' | 'other' | 'unknown'

/** The signed-in origin, person, and space an in-flight file is bound to. */
export type AttachmentScope = {
    origin: string
    userId: string
    email: string
    spaceId: string
    generation: number
}

export type ScopedFileHandle = {
    localId: string
    name: string
    /** Declared byte length. Zero means the length is not known until the handle is read. */
    size: number
    contentType?: string
    width?: number
    height?: number
    read(signal: AbortSignal): AsyncIterable<Uint8Array>
    release(): void | Promise<void>
}

export class AttachmentScopeChanged extends Error {
    constructor() {
        super('The server changed before the file was sent.')
        this.name = 'AttachmentScopeChanged'
    }
}

export function sameScope(left: AttachmentScope, right: AttachmentScope): boolean {
    return (
        left.origin === right.origin &&
        left.userId === right.userId &&
        left.email === right.email &&
        left.spaceId === right.spaceId &&
        left.generation === right.generation
    )
}

export function isUuid(value: string): boolean {
    return uuidPattern.test(value)
}

/**
 * Binds a picked file to the scope and conversation that accepted it. Reading after
 * a sign-out, origin change, or space change fails, and release is idempotent.
 */
export function bindFileHandle(
    handle: ScopedFileHandle,
    scope: AttachmentScope,
    current: () => AttachmentScope | null,
): ScopedFileHandle {
    let released = false
    const ensure = () => {
        if (released) throw new Error('The file is no longer available.')
        const live = current()
        if (!live || !sameScope(live, scope)) throw new AttachmentScopeChanged()
    }
    return {
        localId: handle.localId,
        name: handle.name,
        size: handle.size,
        contentType: handle.contentType,
        width: handle.width,
        height: handle.height,
        read(signal: AbortSignal) {
            ensure()
            throwIfAborted(signal)
            return guardRead(handle.read(signal), ensure, signal)
        },
        async release() {
            if (released) return
            released = true
            await handle.release()
        },
    }
}

export function declaredKind(contentType: string | undefined): DeclaredKind {
    if (!contentType) return 'unknown'
    const media = contentType.split(';', 1)[0]?.trim().toLowerCase() ?? ''
    if (!media) return 'unknown'
    if (imageTypes.has(media)) return 'image'
    if (media.startsWith('text/') || textLikeTypes.has(media)) return 'text'
    if (documentTypes.has(media)) return 'document'
    return 'other'
}

/** A limit the composer can apply before upload. Null when the server must see the bytes. */
export function localAttachmentRefusal(check: AttachmentCheck): AttachmentRefusal | null {
    const name = check.name.trim()
    if (!name || name.length > maxAttachmentNameLength || /[\0\r\n]/.test(name)) {
        return { problem: 'This file name cannot be sent.' }
    }
    if (!Number.isSafeInteger(check.size) || check.size < 0) return { problem: 'The file could not be read.' }
    if (!Number.isSafeInteger(check.count) || check.count < 0) {
        return { problem: 'The saved attachment list could not be read.' }
    }
    if (check.size > check.rules.maxFileBytes) {
        return {
            problem: `This file is ${sizeWords(check.size)}. This server takes files up to ${sizeWords(check.rules.maxFileBytes)}.`,
            refusal: 'too_large',
        }
    }
    if (check.count >= check.rules.maxFilesPerMessage) {
        return {
            problem: `This server's file limit per message is ${check.rules.maxFilesPerMessage}.`,
            refusal: 'too_many',
        }
    }
    if (pixelsExceed(check.width, check.height)) {
        return { problem: 'This picture has more than 32 million pixels.' }
    }
    return typeRefusal(declaredKind(check.contentType), check.rules)
}

export function oversizeProblem(maxFileBytes: number): AttachmentRefusal {
    return {
        problem: `This file is larger than ${sizeWords(maxFileBytes)}, the most this server takes.`,
        refusal: 'too_large',
    }
}

export function attachmentRules(value: unknown): AttachmentRules {
    const record = recordOf(value, 'The server’s file rules could not be read.')
    const maxFileBytes = whole(record.maxFileBytes)
    const maxFilesPerMessage = whole(record.maxFilesPerMessage)
    if (
        maxFileBytes === null ||
        maxFileBytes < 1 ||
        maxFilesPerMessage === null ||
        maxFilesPerMessage < 1 ||
        typeof record.modelReadsImages !== 'boolean' ||
        typeof record.hasSandbox !== 'boolean'
    ) {
        throw new Error('The server’s file rules could not be read.')
    }
    return {
        maxFileBytes,
        maxFilesPerMessage,
        modelReadsImages: record.modelReadsImages,
        hasSandbox: record.hasSandbox,
    }
}

export function fileRuleBytes(value: unknown): number {
    const record = recordOf(value, 'The server’s file rules could not be read.')
    const maxFileBytes = whole(record.maxFileBytes)
    if (maxFileBytes === null || maxFileBytes < 1) throw new Error('The server’s file rules could not be read.')
    return maxFileBytes
}

export function storedAttachment(value: unknown): StoredAttachment {
    const record = recordOf(value, 'The server’s answer could not be read.')
    const id = text(record, 'id')
    if (!isUuid(id)) throw new Error('The server’s answer could not be read.')
    const name = text(record, 'name')
    const contentType = text(record, 'contentType')
    const kind = text(record, 'kind')
    if (kind !== 'image' && kind !== 'text' && kind !== 'other') throw new Error('The server’s answer could not be read.')
    const size = whole(record.size)
    if (size === null || size < 0) throw new Error('The server’s answer could not be read.')
    const file: StoredAttachment = { id, name, size, contentType, kind }
    const width = optionalWhole(record.width)
    const height = optionalWhole(record.height)
    if (width) file.width = width
    if (height) file.height = height
    if (typeof record.caption === 'string' && record.caption) file.caption = record.caption
    return file
}

export type PdfPage = { text: string; image?: string; aspectRatio?: number }
export type NativePreview = string | { text: string; cut: boolean; pages?: PdfPage[] } | null

// Match the isolated PDF worker. Only its bounded raster copies reach the image decoder.
function pdfPreview(pages: unknown[]): NativePreview {
    if (!pages.length || pages.length > 10) return null
    const result: PdfPage[] = []
    let characters = 0
    for (const value of pages) {
        const page = recordOf(value, 'The PDF page could not be read.')
        if (whole(page.number) !== result.length + 1 || typeof page.text !== 'string') return null
        characters += page.text.length
        if (characters > 16_384) return null
        if (page.image == null) {
            result.push({ text: page.text })
            continue
        }
        const encoded = page.image
        if (typeof encoded !== 'string') return null
        const bytes = imageHeader(encoded)
        if (!bytes || bytes.length < 33) return null
        const data = new DataView(bytes.buffer)
        if (data.getUint32(0) !== 0x89504e47 || data.getUint32(4) !== 0x0d0a1a0a ||
            data.getUint32(8) !== 13 || data.getUint32(12) !== 0x49484452) return null
        const width = data.getUint32(16), height = data.getUint32(20)
        if (!width || !height || width * height > 4_000_000) return null
        result.push({ text: page.text, image: 'data:image/png;base64,' + encoded, aspectRatio: width / height })
    }
    return { pages: result, text: result.map(page => page.text).join('\n\n'), cut: false }
}

export function chatPreview(value: unknown): NativePreview {
    const record = recordOf(value, 'The server’s answer could not be read.')
    if ('refusal' in record && record.refusal !== null && record.refusal !== undefined) return null
    if ('image' in record && record.image !== null && record.image !== undefined) {
        if (typeof record.image !== 'string') throw new Error('The server’s answer could not be read.')
        if (!record.image) return null
        return imageUri(record.image)
    }
    if (typeof record.markdown === 'string') return boundedText(record.markdown)
    if (Array.isArray(record.pages)) return pdfPreview(record.pages)
    return null
}

/**
 * An HTML preview address is usable only on https, on another site than the API,
 * with the same 64-character grant the server returned and no other query.
 * The site comparison matches the native file card: the last two host labels.
 */
export function isolatedPreview(apiOrigin: string, address: string, grant: string): string | null {
    if (!grantPattern.test(grant)) return null
    let preview: URL
    let api: URL
    try {
        preview = new URL(address)
        api = new URL(apiOrigin)
    } catch {
        return null
    }
    if (preview.username || preview.password || preview.hash) return null
    if (preview.protocol !== 'https:' || preview.pathname !== '/preview/file') return null
    if (siteOf(preview.hostname) === siteOf(api.hostname) || preview.origin === api.origin) return null
    const keys = [...preview.searchParams.keys()]
    if (keys.length !== 1 || keys[0] !== 'grant' || preview.searchParams.get('grant') !== grant) return null
    return address === preview.origin + '/preview/file?grant=' + grant ? address : null
}

export function sizeWords(bytes: number): string {
    if (bytes < 1024) return `${bytes} bytes`
    if (bytes < 1024 * 1024) return `${rounded(bytes / 1024)} KB`
    if (bytes < 1024 * 1024 * 1024) return `${rounded(bytes / (1024 * 1024))} MB`
    return `${rounded(bytes / (1024 * 1024 * 1024))} GB`
}

function typeRefusal(kind: DeclaredKind, rules: AttachmentRules): AttachmentRefusal | null {
    if (kind === 'unknown' || kind === 'text' || kind === 'document') return null
    if (kind === 'image') {
        if (rules.modelReadsImages) return null
        return {
            problem: pictureRefusal,
            refusal: 'model_cannot_read_images',
        }
    }
    if (rules.hasSandbox) return null
    return {
        problem: 'This bot has no way to open this kind of file. It needs a sandbox for it.',
        refusal: 'nothing_can_open_it',
    }
}

function pixelsExceed(width: number | undefined, height: number | undefined): boolean {
    if (width === undefined || height === undefined) return false
    if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width <= 0 || height <= 0) return false
    if (height > maxImagePixels) return true
    return width > Math.floor(maxImagePixels / height)
}

function boundedText(text: string): { text: string; cut: boolean } {
    if (text.length <= maxPreviewCharacters) return { text, cut: false }
    return { text: text.slice(0, maxPreviewCharacters), cut: true }
}

function imageUri(encoded: string): string | null {
    const bytes = imageHeader(encoded)
    if (!bytes) return null
    const type = imageType(bytes)
    if (!type) return null
    return `data:${type};base64,${encoded}`
}

function imageType(bytes: Uint8Array): string | null {
    if (bytes.length >= 8 && bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) {
        return 'image/png'
    }
    if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return 'image/jpeg'
    if (bytes.length >= 6 && bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46) return 'image/gif'
    if (
        bytes.length >= 12 &&
        bytes[0] === 0x52 &&
        bytes[1] === 0x49 &&
        bytes[2] === 0x46 &&
        bytes[3] === 0x46 &&
        bytes[8] === 0x57 &&
        bytes[9] === 0x45 &&
        bytes[10] === 0x42 &&
        bytes[11] === 0x50
    ) {
        return 'image/webp'
    }
    return null
}

// Validate the size before decoding. Only the signature and PNG header are needed,
// even on native hosts with no atob and documents containing several scans.
function imageHeader(encoded: string): Uint8Array | null {
    if (encoded.length > Math.ceil(maxNativeImageBytes / 3) * 4) return null
    if (encoded.length % 4 || !/^[A-Za-z0-9+/]*={0,2}$/.test(encoded)) {
        throw new Error('The server’s answer could not be read.')
    }
    const padding = encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0
    if (encoded.length / 4 * 3 - padding > maxNativeImageBytes) return null
    return decodeBase64(encoded.slice(0, 44))
}

function recordOf(value: unknown, message: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(message)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new Error('The server’s answer could not be read.')
    return value
}

function whole(value: unknown): number | null {
    if (typeof value === 'number' && Number.isSafeInteger(value)) return value
    if (typeof value === 'string' && /^(0|[1-9]\d*)$/.test(value)) {
        const parsed = Number(value)
        return Number.isSafeInteger(parsed) ? parsed : null
    }
    return null
}

function optionalWhole(value: unknown): number | undefined {
    if (value === null || value === undefined) return undefined
    const parsed = whole(value)
    if (parsed === null || parsed < 0) throw new Error('The server’s answer could not be read.')
    return parsed
}

function rounded(value: number): string {
    if (value < 10) {
        const textValue = value.toFixed(1)
        return textValue.endsWith('.0') ? textValue.slice(0, -2) : textValue
    }
    return String(Math.round(value))
}

function siteOf(host: string): string {
    const name = host.replace(/\.$/, '').toLowerCase()
    if (name.includes(':') || /^\d{1,3}(\.\d{1,3}){3}$/.test(name)) return name
    const labels = name.split('.')
    if (labels.length < 2) return name
    return `${labels[labels.length - 2]}.${labels[labels.length - 1]}`
}

async function* guardRead(
    source: AsyncIterable<Uint8Array>,
    ensure: () => void,
    signal: AbortSignal,
): AsyncIterable<Uint8Array> {
    const iterator = source[Symbol.asyncIterator]()
    try {
        while (true) {
            ensure()
            throwIfAborted(signal)
            const step = await iterator.next()
            if (step.done) return
            yield step.value
        }
    } finally {
        await iterator.return?.()
    }
}

function throwIfAborted(signal: AbortSignal) {
    if (!signal.aborted) return
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    throw error
}
