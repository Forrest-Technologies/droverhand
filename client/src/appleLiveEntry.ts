import { isChatPreferenceKey } from './chatTyping.ts'
import type { AttachmentFetch } from './attachmentHandlers.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import { createApiTransport } from './actions.ts'
import type { OwnAlerts, PushHostOptions } from './api.ts'
import { appleSocketNative } from './appleCallSocket.ts'
import type { CallHostFactory } from './callHandlers.ts'
import type { LiveScreenConnect } from './sandboxLiveScreen.ts'
import type { LiveScreenSocketNative } from './liveScreenSocket.ts'
import type { Request } from './client.ts'
import type { FetchLike } from './http.ts'
import type { SecretStore } from './session.ts'

export type AppleSecureStorageStatus = {
    available: boolean
    sessionOnly: boolean
}

export type AppleSecureStorage = {
    status: () => Promise<AppleSecureStorageStatus>
    get: (key: string) => Promise<string | null>
    set: (key: string, value: string) => Promise<void>
    remove: (key: string) => Promise<void>
    clearPrefix: (prefix: string) => Promise<void>
}

export type AppleEntryHost = {
    secureStorage: AppleSecureStorage
    fetch?: FetchLike
    attachmentFetch?: AttachmentFetch
    files?: HostFileOperations
    sharing?: import('./fileSharing').ShareHost
    push?: PushHostOptions
    runStatus?: import('./runStatus.ts').RunStatusNative | null
    ownAlerts?: OwnAlerts
    speech?: import('./speechControls.ts').SpeechHost
    call?: CallHostFactory
    liveScreenConnect?: LiveScreenConnect
    liveScreenSocket?: LiveScreenSocketNative
    terminalNative?: import('./sandboxTerminalTransport.ts').SandboxTerminalNative | null
}

const unavailable = 'Apple streaming HTTP is unavailable on this host.'
const attachmentsUnavailable = 'Apple attachment HTTP is unavailable on this host.'

/**
 * The Apple development host uses the shared HTTP client. It fails closed when
 * #1851 has not supplied appleFetch. It does not fall back to a sample fixture
 * or to React Native's default fetch.
 */
export function createAppleEntryTransport(host: AppleEntryHost): Request {
    if (!host.fetch) throw new Error(unavailable)
    if (!host.attachmentFetch) throw new Error(attachmentsUnavailable)
    return createApiTransport({
        mode: 'device',
        store: appleDeviceStore(host.secureStorage),
        fetch: host.fetch,
        attachmentFetch: host.attachmentFetch,
        files: host.files,
        sharing: host.sharing,
        push: host.push,
        runStatus: host.runStatus,
        ownAlerts: host.ownAlerts,
        call: host.call,
        speech: host.speech,
        liveScreenConnect: host.liveScreenConnect,
        liveScreenSocket: host.liveScreenSocket ?? appleSocketNative(),
        terminalNative: host.terminalNative === undefined ? appleSocketNative() : host.terminalNative,
    })
}

function draftKey(key: string): boolean {
    return key.startsWith('drover.local.v1:')
}

function refuseSecret(status: AppleSecureStorageStatus): void {
    if (!status.available || status.sessionOnly) {
        throw new Error('Secure storage is unavailable for this session.')
    }
}

/** A session-only store must not look like a saved refresh token. */
export function appleDeviceStore(storage: AppleSecureStorage): SecretStore {
    return {
        get: (key) => storage.get(key),
        async set(key, value) {
            const status = await storage.status()
            // The native store keeps local drafts in memory when Keychain is unavailable.
            if (status.sessionOnly && (draftKey(key) || isChatPreferenceKey(key))) return storage.set(key, value)
            refuseSecret(status)
            await storage.set(key, value)
            if (draftKey(key)) return
            refuseSecret(await storage.status())
        },
        remove: (key) => storage.remove(key),
    }
}
