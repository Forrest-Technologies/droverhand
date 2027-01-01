import { isChatPreferenceKey } from './chatTyping.ts'
import type { AttachmentFetch } from './attachmentHandlers.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import { createApiTransport } from './actions.ts'
import { createAndroidFixtureTransport, type AndroidFixtureHost } from './androidFixtureTransport.ts'
import type { PushHostOptions } from './api.ts'
import type { AndroidSocketNative } from './androidCallSocket.ts'
import type { CallHostFactory } from './callHandlers.ts'
import type { Request } from './client.ts'
import type { LiveScreenConnect } from './sandboxLiveScreen.ts'
import type { FetchLike, FetchResponse } from './http.ts'
import type { SecretStore } from './session.ts'

export type AndroidEntryHost = AndroidFixtureHost & {
    live: boolean
    fetch?: FetchLike
    attachmentFetch?: AttachmentFetch
    sharing?: import('./fileSharing').ShareHost
    files?: HostFileOperations
    push?: PushHostOptions
    unifiedPush?: import('./push/unifiedHost.ts').UnifiedPushHost
    runStatus?: import('./runStatus.ts').RunStatusNative | null
    speech?: import('./speechControls.ts').SpeechHost
    call?: CallHostFactory
    socket?: AndroidSocketNative
    liveScreenConnect?: LiveScreenConnect
    terminalNative?: import('./sandboxTerminalTransport.ts').SandboxTerminalNative | null
}

export type AndroidStreamingNative = {
    open(request: {
        id: string
        url: string
        method: string
        headers: Record<string, string>
        body?: string
        bodyBase64?: string
    }): Promise<{
        id: string
        status: number
        headers: Record<string, string>
        setCookies: string[]
    }>
    read(id: string): Promise<{ done: boolean; chunk?: string | null }>
    cancel(id: string): Promise<void>
}

export type AndroidHttpInit = {
    method: string
    headers: Headers
    body?: string
    bodyBase64?: string
    redirect: 'manual'
    credentials: 'include' | 'omit'
    signal: AbortSignal
}

const unavailable = 'Live Android networking is unavailable on this host.'
const attachmentsUnavailable = 'Live Android attachment HTTP is unavailable on this host.'

/**
 * Sample builds stay on the labeled fixture. A live build uses the shared HTTP
 * client and fails closed when the streaming adapter is missing.
 */
export function createAndroidEntryTransport(host: AndroidEntryHost): Request {
    if (!host.live) {
        return createAndroidFixtureTransport({
            secureStorage: host.secureStorage,
            pickFile: host.pickFile,
            takePaste: host.takePaste,
            now: host.now,
            stepDelayMs: host.stepDelayMs,
        })
    }
    if (!host.fetch) throw new Error(unavailable)
    if (!host.attachmentFetch) throw new Error(attachmentsUnavailable)
    return createApiTransport({
        mode: 'device',
        store: androidDeviceStore(host.secureStorage),
        fetch: host.fetch,
        attachmentFetch: host.attachmentFetch,
        files: host.files,
        sharing: host.sharing,
        push: host.push,
        unifiedPush: host.unifiedPush,
        runStatus: host.runStatus,
        call: host.call,
        speech: host.speech,
        liveScreenConnect: host.liveScreenConnect,
        liveScreenSocket: host.socket,
        terminalNative: host.terminalNative,
    })
}

/** A session-only store must not look like a saved refresh token. */
export function androidDeviceStore(storage: AndroidFixtureHost['secureStorage']): SecretStore {
    return {
        get: (key) => storage.get(key),
        async set(key, value) {
            const status = await storage.status()
            // Native session-only storage keeps drafts in memory when Keystore is unavailable.
            if (status.sessionOnly && (key.startsWith('drover.local.v1:') || isChatPreferenceKey(key))) return storage.set(key, value)
            if (!status.available || status.sessionOnly) {
                throw new Error('Secure storage is unavailable for this session.')
            }
            await storage.set(key, value)
        },
        remove: (key) => storage.remove(key),
    }
}

export function createAndroidStreamingFetch(native: AndroidStreamingNative | undefined): FetchLike {
    const send = createAndroidNativeFetch(native)
    return (url, init) => send(url, init)
}

// JSON, SSE, and file transfers share the native module’s request table.
let nextId = 0

export function createAndroidNativeFetch(
    native: AndroidStreamingNative | undefined,
): (url: string, init: AndroidHttpInit) => Promise<FetchResponse> {
    if (!native?.open || !native.read || !native.cancel) throw new Error(unavailable)
    return async (url, init) => {
        if (init.body != null && init.bodyBase64 != null) {
            throw new Error('The request could not be sent.')
        }
        nextId += 1
        const id = `drover-http-${nextId}`
        const headers: Record<string, string> = {}
        init.headers.forEach((value, key) => {
            headers[key] = value
        })
        let stopped = false
        const stop = () => {
            if (stopped) return
            stopped = true
            void native.cancel(id).catch(() => {})
        }
        if (init.signal.aborted) {
            stop()
            throw abortError()
        }
        const onAbort = () => stop()
        init.signal.addEventListener('abort', onAbort, { once: true })
        let opened: Awaited<ReturnType<AndroidStreamingNative['open']>>
        try {
            opened = await native.open({
                id,
                url,
                method: init.method,
                headers,
                body: init.body,
                bodyBase64: init.bodyBase64,
            })
        } catch (error) {
            init.signal.removeEventListener('abort', onAbort)
            if (init.signal.aborted || stopped) throw abortError()
            throw error
        }
        let readerUsed = false
        const pull = async (): Promise<{ done: boolean; value?: Uint8Array }> => {
            if (init.signal.aborted) {
                stop()
                throw abortError()
            }
            let step: { done: boolean; chunk?: string | null }
            try {
                step = await native.read(opened.id)
            } catch (error) {
                if (init.signal.aborted || stopped) throw abortError()
                throw error
            }
            if (step.done || step.chunk == null) {
                init.signal.removeEventListener('abort', onAbort)
                return { done: true }
            }
            return { done: false, value: bytesFromBase64(step.chunk) }
        }
        const body = {
            async cancel() {
                stop()
                init.signal.removeEventListener('abort', onAbort)
            },
            getReader() {
                if (readerUsed) throw new Error('The response could not be read.')
                readerUsed = true
                return {
                    read: pull,
                    async cancel() {
                        stop()
                        init.signal.removeEventListener('abort', onAbort)
                    },
                }
            },
        }
        const response: FetchResponse = {
            ok: opened.status >= 200 && opened.status < 300,
            status: opened.status,
            type: 'basic',
            headers: {
                get(name: string) {
                    const target = name.toLowerCase()
                    if (target === 'set-cookie') return null
                    for (const [key, value] of Object.entries(opened.headers)) {
                        if (key.toLowerCase() === target) return value
                    }
                    return null
                },
                getSetCookie() {
                    return opened.setCookies.slice()
                },
            },
            async text() {
                const bytes = await readAll(pull)
                return decodeUtf8(bytes)
            },
            body,
        }
        return response
    }
}

function abortError(): Error {
    const error = new Error('The request was cancelled.')
    error.name = 'AbortError'
    return error
}

async function readAll(pull: () => Promise<{ done: boolean; value?: Uint8Array }>): Promise<Uint8Array> {
    const parts: Uint8Array[] = []
    let total = 0
    for (;;) {
        const step = await pull()
        if (step.done) break
        if (!step.value || step.value.length === 0) continue
        parts.push(step.value)
        total += step.value.length
    }
    const out = new Uint8Array(total)
    let offset = 0
    for (const part of parts) {
        out.set(part, offset)
        offset += part.length
    }
    return out
}

function decodeUtf8(bytes: Uint8Array): string {
    const codec = (globalThis as { TextDecoder?: new () => { decode(input?: Uint8Array): string } }).TextDecoder
    if (!codec) throw new Error('This host cannot read a text stream.')
    return new codec().decode(bytes)
}

export function bytesToBase64(bytes: Uint8Array): string {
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

export function bytesFromBase64(value: string): Uint8Array {
    if (value.length === 0) return new Uint8Array()
    if (value.length % 4 !== 0 || !/^[A-Za-z0-9+/]*={0,2}$/.test(value)) {
        throw new Error('The response could not be read.')
    }
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    const clean = value.replace(/=+$/, '')
    const out = new Uint8Array((clean.length * 3) >> 2)
    let buffer = 0
    let bits = 0
    let written = 0
    for (const char of clean) {
        const index = alphabet.indexOf(char)
        if (index < 0) throw new Error('The response could not be read.')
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
