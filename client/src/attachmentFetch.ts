// Bounded binary fetch for chat attachments. JSON helpers must not carry file bytes.
// See client/attachments.md.

import type { AttachmentFetch, AttachmentFetchResponse, UploadBody } from './attachmentHandlers.ts'

export type AttachmentPlatformResponse = {
    ok: boolean
    status: number
    type: string
    headers: { get(name: string): string | null }
    text(): Promise<string>
    arrayBuffer?: () => Promise<ArrayBuffer>
    body?: {
        getReader?: () => {
            read(): Promise<{ done: boolean; value?: Uint8Array }>
            cancel(): Promise<void>
        }
        cancel?: () => Promise<void>
    } | null
}

export type AttachmentPlatformFetch = (
    url: string,
    init: {
        method: string
        headers: Headers
        body?: string | Uint8Array
        redirect: 'manual'
        credentials: 'include' | 'omit'
        signal: AbortSignal
    },
) => Promise<AttachmentPlatformResponse>

/** Matches the native attachment adapters. A larger declared upload is refused before it is buffered. */
export const attachmentMaxBytes = 64 * 1024 * 1024

const unreadable = 'The file could not be read.'
const oversize = 'The body is larger than the limit.'

/**
 * Turns a platform fetch into the attachment adapter. Upload bodies are
 * collected into a bounded binary buffer so HTTP/1.1 browsers never require
 * streaming request bodies, Content-Length is set from the collected byte
 * length, redirects stay manual, and a download stops at the caller's limit.
 */
export function createBoundedAttachmentFetch(
    fetchImpl: AttachmentPlatformFetch = defaultFetch(),
): AttachmentFetch {
    return async (url, init) => {
        const headers = new Headers(init.headers)
        let body: string | Uint8Array | undefined
        if (typeof init.body === 'string') {
            body = init.body
        } else if (init.body) {
            const bytes = await collectUpload(init.body, init.signal)
            setLength(headers, bytes.byteLength)
            body = bytes
        }
        const response = await fetchImpl(url, {
            method: init.method,
            headers,
            body,
            redirect: 'manual',
            credentials: init.credentials,
            signal: init.signal,
        })
        return wrapAttachmentResponse(response)
    }
}

export function wrapAttachmentResponse(response: AttachmentPlatformResponse): AttachmentFetchResponse {
    return {
        ok: response.ok,
        status: response.status,
        type: response.type,
        headers: response.headers,
        text: () => response.text(),
        bytes: (limit, signal) => readBounded(response, limit, signal),
    }
}

function defaultFetch(): AttachmentPlatformFetch {
    const fetchImpl = (globalThis as { fetch?: AttachmentPlatformFetch }).fetch
    if (!fetchImpl) throw new Error('This host has no fetch.')
    return fetchImpl.bind(globalThis) as AttachmentPlatformFetch
}

function setLength(headers: Headers, length: number) {
    if (!Number.isSafeInteger(length) || length < 0) throw new Error(unreadable)
    try {
        headers.set('Content-Length', String(length))
    } catch {
        // A browser forbids setting Content-Length from page script. Passing a
        // Uint8Array body lets the browser set Content-Length itself over HTTP/1.1.
    }
}

async function collectUpload(body: UploadBody, signal: AbortSignal): Promise<Uint8Array> {
    if (!Number.isSafeInteger(body.length) || body.length < 0) throw new Error(unreadable)
    if (body.length > attachmentMaxBytes) throw new Error(oversize)
    if (signal.aborted) throw abortError()
    const out = new Uint8Array(body.length)
    let offset = 0
    for (;;) {
        if (signal.aborted) throw abortError()
        const chunk = await observe(signal, body.next(signal))
        if (!chunk) break
        if (!(chunk instanceof Uint8Array)) throw new Error(unreadable)
        if (offset + chunk.byteLength > body.length || offset + chunk.byteLength > attachmentMaxBytes) {
            throw new Error(oversize)
        }
        out.set(chunk, offset)
        offset += chunk.byteLength
    }
    if (signal.aborted) throw abortError()
    if (offset !== body.length) throw new Error(unreadable)
    return out
}

async function readBounded(
    response: AttachmentPlatformResponse,
    limit: number,
    signal: AbortSignal,
): Promise<Uint8Array> {
    if (!Number.isSafeInteger(limit) || limit < 0) throw new Error('The server’s file rules could not be read.')
    if (signal.aborted) throw abortError()
    const reader = response.body?.getReader?.()
    if (reader) return readReader(reader, limit, signal)
    if (typeof response.arrayBuffer === 'function') {
        const buffer = await observe(signal, response.arrayBuffer())
        if (buffer.byteLength > limit) throw new Error(oversize)
        return new Uint8Array(buffer)
    }
    throw new Error('The server’s answer could not be read.')
}

async function readReader(
    reader: {
        read(): Promise<{ done: boolean; value?: Uint8Array }>
        cancel(): Promise<void>
    },
    limit: number,
    signal: AbortSignal,
): Promise<Uint8Array> {
    const parts: Uint8Array[] = []
    let total = 0
    try {
        while (true) {
            if (signal.aborted) throw abortError()
            const step = await observe(signal, reader.read())
            if (step.done) break
            const value = asBytes(step.value)
            if (value.byteLength === 0) continue
            total += value.byteLength
            if (total > limit) throw new Error(oversize)
            parts.push(value)
        }
    } catch (error) {
        await reader.cancel().catch(() => {})
        throw error
    }
    const bytes = new Uint8Array(total)
    let offset = 0
    for (const part of parts) {
        bytes.set(part, offset)
        offset += part.byteLength
    }
    return bytes
}

function asBytes(value: Uint8Array | undefined): Uint8Array {
    if (!value) return new Uint8Array()
    if (value instanceof Uint8Array) return value
    return new Uint8Array(value)
}

function observe<T>(signal: AbortSignal, work: Promise<T>): Promise<T> {
    if (signal.aborted) return Promise.reject(abortError())
    return new Promise((resolve, reject) => {
        const onAbort = () => reject(abortError())
        signal.addEventListener('abort', onAbort, { once: true })
        work.then(resolve, reject).finally(() => signal.removeEventListener('abort', onAbort))
    })
}

function abortError(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}
