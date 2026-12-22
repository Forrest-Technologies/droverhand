import type { AttachmentPlatformFetch, AttachmentPlatformResponse } from './attachmentFetch.ts'
import type { FetchLike, FetchResponse } from './http.ts'
import { pageOriginOf } from './sessionScope.ts'

const unavailable = 'Browser HTTP is unavailable on this host.'
const missingOrigin = 'The browser page origin is unavailable.'
const foreign = 'The request did not name an API on the selected DroverHand server.'
const chatSend =
    /^\/api\/spaces\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/threads\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/messages$/i

export type BrowserFetchHost = {
    pageOrigin?: string
    fetch?: FetchLike
}

export type BrowserAttachmentHost = {
    pageOrigin?: string
    fetch?: AttachmentPlatformFetch
}

/**
 * Same-origin browser fetch. Cookies travel with the page. A request that
 * leaves the page origin is refused. Missing fetch or origin fails closed.
 */
export function createBrowserFetch(host: BrowserFetchHost = {}): FetchLike {
    const send = createBrowserPlatformFetch(host)
    return (url, init) => send(url, init)
}

/** Same-origin fetch that can carry bounded binary attachment bodies. */
export function createBrowserAttachmentFetch(host: BrowserAttachmentHost = {}): AttachmentPlatformFetch {
    return createBrowserPlatformFetch(host)
}

function createBrowserPlatformFetch(host: {
    pageOrigin?: string
    fetch?: AttachmentPlatformFetch | FetchLike
}): AttachmentPlatformFetch {
    const pageOrigin = pageOriginOf(host.pageOrigin)
    if (!pageOrigin) throw new Error(missingOrigin)
    const fetchImpl = (host.fetch ?? defaultFetch()) as AttachmentPlatformFetch
    return async (url, init) => {
        const parsed = sameOriginUrl(url, pageOrigin)
        const headers = new Headers(init.headers)
        headers.delete('cookie')
        headers.delete('authorization')
        // One identity per deliberate send, attached before the network so a
        // transparent replay of this same request keeps the same key.
        if (init.method === 'POST' && chatSend.test(parsed.pathname) && !headers.has('Idempotency-Key')) {
            headers.set('Idempotency-Key', requestIdentity())
        }
        const response = await fetchImpl(parsed.href, {
            method: init.method,
            headers,
            body: init.body,
            redirect: 'manual',
            credentials: init.credentials === 'omit' ? 'omit' : 'include',
            signal: init.signal,
        })
        return response as AttachmentPlatformResponse & FetchResponse
    }
}

function sameOriginUrl(url: string, pageOrigin: string): URL {
    let parsed: URL
    try {
        parsed = new URL(url)
    } catch {
        throw new Error(foreign)
    }
    if (parsed.origin !== pageOrigin) throw new Error(foreign)
    return parsed
}

function requestIdentity(): string {
    const host = globalThis as { crypto?: { randomUUID?: () => string } }
    if (host.crypto?.randomUUID) return host.crypto.randomUUID()
    // The key only has to be unique, so fall back to a random version-4 id when the host has no
    // crypto.randomUUID.
    return '00000000-0000-4000-8000-000000000000'.replace(/0/g, () => Math.floor(Math.random() * 16).toString(16))
}

function defaultFetch(): AttachmentPlatformFetch {
    const fetchImpl = (globalThis as { fetch?: AttachmentPlatformFetch }).fetch
    if (!fetchImpl) throw new Error(unavailable)
    return fetchImpl.bind(globalThis) as AttachmentPlatformFetch
}
