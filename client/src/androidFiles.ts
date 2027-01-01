// Android host file operations. The native module lives on Drover.
// Screens never import this; the Android entry point passes it as `files`.

import { attachmentReadBytes } from './attachmentBounds.ts'
import type { HostFileOperations, HostPickedFile } from './attachmentHost.ts'
import type { PickedAndroidFile, PickFileRequest } from './bridge.android.ts'

export type AndroidFilesNative = {
    pick(options: PickFileRequest): Promise<PickedAndroidFile | null>
    takePaste?(ticket: number): Promise<PickedAndroidFile | null>
    read(localId: string, offset: number, length: number): Promise<string>
    release(localId: string): Promise<void>
    save?(name: string, bytesBase64: string): Promise<void>
}

const unavailable = 'The file picker is unavailable on this device.'
const portraitMaxBytes = 4 * 1024 * 1024

export function createAndroidFileOperations(native: AndroidFilesNative | null | undefined): HostFileOperations {
    return {
        async pick({ ticket, purpose, onThumbnail }) {
            if (!native) throw new Error(unavailable)
            let picked: PickedAndroidFile | null
            if (ticket === undefined) picked = await native.pick(pickRequest(purpose))
            else {
                if (purpose !== 'attachment' || !native.takePaste) throw new Error('Paste the image again.')
                picked = await native.takePaste(ticket)
                if (picked?.thumbnail) onThumbnail?.(picked.thumbnail)
            }
            if (!picked) return null
            if (picked.problem) return { problem: picked.problem }
            return androidHandle(native, picked)
        },
        async save(file) {
            if (!native?.save) throw new Error('This device cannot keep that file.')
            const name = file.name && file.name.trim() ? file.name : 'download'
            await native.save(name, encodeBase64(file.bytes))
        },
    }
}

function pickRequest(purpose: PickFileRequest['purpose']): PickFileRequest {
    if (purpose === 'portrait') {
        return {
            mimeTypes: ['image/png', 'image/jpeg', 'image/webp'],
            maxBytes: portraitMaxBytes,
            purpose: 'portrait',
        }
    }
    return { mimeTypes: ['*/*'], purpose }
}

export function androidHandle(native: AndroidFilesNative, picked: PickedAndroidFile): HostPickedFile {
    if (!picked.id || !picked.name) throw new Error('The file could not be read.')
    let released = false
    return {
        localId: picked.id,
        name: picked.name,
        size: Number.isSafeInteger(picked.size) && picked.size >= 0 ? picked.size : 0,
        contentType: picked.contentType,
        width: picked.width,
        height: picked.height,
        async *read(signal: AbortSignal) {
            let offset = 0
            while (true) {
                if (released) throw new Error('The file is no longer available.')
                if (signal.aborted) throw abortError()
                const encoded = await native.read(picked.id, offset, attachmentReadBytes)
                const chunk = decodeBase64(encoded)
                if (chunk.byteLength === 0) return
                yield chunk
                offset += chunk.byteLength
                if (picked.size > 0 && offset >= picked.size) return
            }
        },
        async release() {
            if (released) return
            released = true
            await native.release(picked.id).catch(() => {})
        },
    }
}

export function encodeBase64(bytes: Uint8Array): string {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    let out = ''
    for (let index = 0; index < bytes.byteLength; index += 3) {
        const a = bytes[index] ?? 0
        const b = bytes[index + 1]
        const c = bytes[index + 2]
        const triple = (a << 16) | ((b ?? 0) << 8) | (c ?? 0)
        out += alphabet[(triple >> 18) & 63]
        out += alphabet[(triple >> 12) & 63]
        out += b === undefined ? '=' : alphabet[(triple >> 6) & 63]
        out += c === undefined ? '=' : alphabet[triple & 63]
    }
    return out
}

function decodeBase64(value: string): Uint8Array {
    if (value.length === 0) return new Uint8Array()
    if (value.length % 4 !== 0 || !/^[A-Za-z0-9+/]*={0,2}$/.test(value)) {
        throw new Error('The file could not be read.')
    }
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    const clean = value.replace(/=+$/, '')
    const out = new Uint8Array((clean.length * 3) >> 2)
    let buffer = 0
    let bits = 0
    let written = 0
    for (const char of clean) {
        const index = alphabet.indexOf(char)
        if (index < 0) throw new Error('The file could not be read.')
        buffer = (buffer << 6) | index
        bits += 6
        if (bits >= 8) {
            bits -= 8
            out[written] = (buffer >> bits) & 0xff
            written += 1
        }
    }
    return written === out.length ? out : out.slice(0, written)
}

function abortError(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}
