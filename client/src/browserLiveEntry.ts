import { createBoundedAttachmentFetch } from './attachmentFetch.ts'
import type { AttachmentFetch } from './attachmentHandlers.ts'
import { isChatPreferenceKey } from './chatTyping.ts'
import { createApiTransport } from './actions.ts'
import { readBrowserAntiforgery } from './browserAntiforgery.ts'
import { createBrowserRecorder } from './browserRecorder.ts'
import { createBrowserSpeechPlayback } from './browserSpeechPlayback.ts'
import { browserCallFetch } from './browserCall.ts'
import { createBrowserCallHost, type BrowserCallHost } from './browserCallRuntime.ts'
import type { AttachmentPlatformFetch } from './attachmentFetch.ts'
import { createBrowserAttachmentFetch, createBrowserFetch, type BrowserFetchHost } from './browserFetch.ts'
import { createBrowserFileOperations, type BrowserFileHost } from './browserFiles.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import type { CallHostFactory } from './callHandlers.ts'
import type { Request } from './client.ts'
import type { WebPushHost } from './push/index.ts'
import type { SecretStore } from './session.ts'
import { pageOriginOf } from './sessionScope.ts'

export type BrowserEntryHost = Omit<BrowserFetchHost, 'fetch'> &
    BrowserFileHost & {
        fetch?: BrowserFetchHost['fetch'] | AttachmentPlatformFetch
        attachmentFetch?: AttachmentFetch
        files?: HostFileOperations
        call?: CallHostFactory
        callHost?: Omit<BrowserCallHost, 'pageOrigin'>
        store?: SecretStore
        readCookie?: () => string | null
        readAntiforgery?: (origin: string) => string | null
        webPush?: WebPushHost
    }

const missingOrigin = 'The browser page origin is unavailable.'

/**
 * The browser host uses the shared HTTP client on the page origin. It fails
 * closed when fetch or the page origin is missing. It does not fall back to
 * the managed gateway or to a sample fixture.
 */
export function createBrowserEntryTransport(host: BrowserEntryHost = {}): Request {
    const pageOrigin = pageOriginOf(host.pageOrigin)
    if (!pageOrigin) throw new Error(missingOrigin)
    const fetch = createBrowserFetch({ pageOrigin, fetch: host.fetch as BrowserFetchHost['fetch'] })
    const files = host.files ?? createBrowserFileOperations({ pick: host.pick, save: host.save })
    const call =
        host.call ??
        createBrowserCallHost({
            ...host.callHost,
            pageOrigin,
            fetch: host.callHost?.fetch ?? browserCallFetch(fetch),
        })
    return createApiTransport({
        mode: 'browser',
        pageOrigin,
        fetch,
        attachmentFetch:
            host.attachmentFetch ??
            createBoundedAttachmentFetch(
                createBrowserAttachmentFetch({ pageOrigin, fetch: host.fetch as AttachmentPlatformFetch | undefined }),
            ),
        files,
        call,
        speech: (session) => ({
            platform: 'browser',
            recorder: (maxBytes) => createBrowserRecorder(session, { maxBytes }),
            playback: createBrowserSpeechPlayback(session),
        }),
        store: host.store ?? browserDraftStore(),
        readAntiforgery: host.readAntiforgery ?? readBrowserAntiforgery({ pageOrigin, readCookie: host.readCookie }),
        webPush: host.webPush,
    })
}

/** Drafts stay in this page. A browser never stores a device refresh token. */
export function browserDraftStore(storage?: DraftStorage): SecretStore {
    const memory = new Map<string, string>()
    const drafts = storage ?? browserStorage('sessionStorage')
    const preferences = storage ?? browserStorage('localStorage') ?? drafts
    function backingFor(key: string) {
        return isChatPreferenceKey(key) ? preferences : drafts
    }
    return {
        async get(key) {
            if (!draftKey(key) && !isChatPreferenceKey(key)) return null
            const backing = backingFor(key)
            if (backing) return backing.getItem(key)
            return memory.get(key) ?? null
        },
        async set(key, value) {
            if (!draftKey(key) && !isChatPreferenceKey(key)) throw new Error('The browser does not store a device session.')
            const backing = backingFor(key)
            if (backing) backing.setItem(key, value)
            else memory.set(key, value)
        },
        async remove(key) {
            if (!draftKey(key) && !isChatPreferenceKey(key)) return
            const backing = backingFor(key)
            if (backing) backing.removeItem(key)
            else memory.delete(key)
        },
    }
}

function draftKey(key: string): boolean {
    return key.startsWith('drover.local.v1:')
}

type DraftStorage = {
    getItem(key: string): string | null
    setItem(key: string, value: string): void
    removeItem(key: string): void
}

function browserStorage(name: 'localStorage' | 'sessionStorage'): DraftStorage | undefined {
    try {
        const storage = (globalThis as { sessionStorage?: DraftStorage; localStorage?: DraftStorage })[name]
        if (!storage?.getItem || !storage.setItem || !storage.removeItem) return undefined
        return storage
    } catch {
        return undefined
    }
}
