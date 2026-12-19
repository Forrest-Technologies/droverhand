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

type ByteStream = {
    getReader?: () => {
        read(): Promise<{ done: boolean; value?: Uint8Array }>
        cancel(): Promise<void>
    }
}

type StreamController = {
    enqueue(chunk: Uint8Array): void
    close(): void
    error(reason: unknown): void
}

type ByteStreamConstructor = new (init: {
    pull?(controller: StreamController): void | Promise<void>
    cancel?(): void
}) => ByteStream

export type AttachmentPlatformFetch = (
    url: string,
    init: {
        method: string
        headers: Headers
        body?: string | ByteStream
        redirect: 'manual'
        credentials: 'include' | 'omit'
        signal: AbortSignal
        duplex?: 'half'
    },
) => Promise<AttachmentPlatformResponse>

const oversize = 'The body is larger than the limit.'

/**
 * Turns a platform fetch into the attachment adapter. Upload bodies are pulled
 * chunk by chunk, Content-Length is set from the declared length, redirects stay
 * manual, and a download stops at the caller's byte limit.
 */
export function createBoundedAttachmentFetch(
    fetchImpl: AttachmentPlatformFetch = defaultFetch(),
): AttachmentFetch {
    return async (url, init) => {
        const headers = new Headers(init.headers)
        let body: string | ByteStream | undefined
        let duplex: 'half' | undefined
        if (typeof init.body === 'string') {
            body = init.body
        } else if (init.body) {
            setLength(headers, init.body.length)
            body = uploadStream(init.body, init.signal)
            duplex = 'half'
        }
        const response = await fetchImpl(url, {
            method: init.method,
            headers,
            body,
            redirect: 'manual',
            credentials: init.credentials,
            signal: init.signal,
            duplex,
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
    if (!Number.isSafeInteger(length) || length < 0) throw new Error('The file could not be read.')
    try {
        headers.set('Content-Length', String(length))
    } catch {
        // A browser forbids setting Content-Length from page script. The adapter still
        // writes a stream of that length, and a native host can set the header.
    }
}

function uploadStream(body: UploadBody, signal: AbortSignal): ByteStream {
    const Stream = (globalThis as { ReadableStream?: ByteStreamConstructor }).ReadableStream
    if (!Stream) throw new Error('This host cannot send a file.')
    return new Stream({
        async pull(controller) {
            if (signal.aborted) {
                controller.error(abortError())
                return
            }
            const chunk = await body.next(signal)
            if (!chunk) {
                controller.close()
                return
            }
            controller.enqueue(chunk)
        },
        cancel() {
            // The handler's abort signal stops the next pull.
        },
    })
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
