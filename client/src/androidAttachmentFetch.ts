// Bounded Android attachment fetch. File bytes travel as Base64 on the native
// bridge so a UTF-8 string body cannot rewrite them. See client/attachments.md.

import { wrapAttachmentResponse } from './attachmentFetch.ts'
import type { AttachmentFetch, UploadBody } from './attachmentHandlers.ts'
import {
    bytesToBase64,
    createAndroidNativeFetch,
    type AndroidStreamingNative,
} from './androidLiveEntry.ts'

/** Matches AndroidHttpBody.MAX_BYTES. A larger declared upload is refused before it is buffered. */
export const androidAttachmentMaxBytes = 64 * 1024 * 1024

const unavailable = 'Live Android networking is unavailable on this host.'
const unreadable = 'The file could not be read.'
const oversize = 'The body is larger than the limit.'

/** Attachment port for the Android host. Fails closed when the streaming module is missing. */
export function createAndroidAttachmentFetch(native: AndroidStreamingNative | undefined): AttachmentFetch {
    if (typeof native?.open !== 'function' || typeof native.read !== 'function' || typeof native.cancel !== 'function') {
        throw new Error(unavailable)
    }
    const send = createAndroidNativeFetch(native)
    return async (url, init) => {
        let body: string | undefined
        let bodyBase64: string | undefined
        if (typeof init.body === 'string') {
            body = init.body
        } else if (init.body) {
            const bytes = await collectUpload(init.body, init.signal)
            bodyBase64 = bytesToBase64(bytes)
            setLength(init.headers, bytes.byteLength)
        }
        const response = await send(url, {
            method: init.method,
            headers: init.headers,
            body,
            bodyBase64,
            redirect: init.redirect,
            credentials: init.credentials,
            signal: init.signal,
        })
        return wrapAttachmentResponse(response)
    }
}

async function collectUpload(body: UploadBody, signal: AbortSignal): Promise<Uint8Array> {
    if (!Number.isSafeInteger(body.length) || body.length < 0) throw new Error(unreadable)
    if (body.length > androidAttachmentMaxBytes) throw new Error(oversize)
    const out = new Uint8Array(body.length)
    let offset = 0
    for (;;) {
        if (signal.aborted) throw abortError()
        const chunk = await body.next(signal)
        if (!chunk) break
        if (!(chunk instanceof Uint8Array)) throw new Error(unreadable)
        if (offset + chunk.byteLength > body.length || offset + chunk.byteLength > androidAttachmentMaxBytes) {
            throw new Error(oversize)
        }
        out.set(chunk, offset)
        offset += chunk.byteLength
    }
    if (offset !== body.length) throw new Error(unreadable)
    return out
}

function setLength(headers: Headers, length: number) {
    try {
        headers.set('Content-Length', String(length))
    } catch {
        // A native host can set the header. The declared length still bounds the body.
    }
}

function abortError(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}
