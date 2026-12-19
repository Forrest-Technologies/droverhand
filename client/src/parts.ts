import type { StoredFile } from './client'
export type Attachment = Pick<StoredFile, 'id' | 'name' | 'size'> & Partial<StoredFile>
export function previewOf(item: Attachment): StoredFile | undefined {
    if (typeof item.kind !== 'string' || typeof item.contentType !== 'string') return
    return { ...item, kind: item.kind, contentType: item.contentType }
}
export type Quoted = { id: string; text: string }
export type Parts = { files: Attachment[]; quote?: Quoted }

export const empty: Parts = { files: [] }

export function encode(parts: Parts) {
    return parts.files.length || parts.quote ? JSON.stringify(parts) : ''
}

export function decode(raw: string | null): Parts {
    if (!raw) return empty
    const p = JSON.parse(raw)
    const valid = (item: any) => item && typeof item.id === 'string' && item.id.length > 0
    if (
        !Array.isArray(p?.files) ||
        !p.files.every(
            (v: any) =>
                valid(v) && typeof v.name === 'string' && Number.isSafeInteger(v.size) && v.size >= 0,
        ) ||
        (p.quote && (!valid(p.quote) || typeof p.quote.text !== 'string'))
    ) {
        throw new Error('The saved attachment list could not be read.')
    }
    return p
}

export function canSend(input: string, parts: Parts) {
    return input.trim().length > 0 || parts.files.length > 0
}
