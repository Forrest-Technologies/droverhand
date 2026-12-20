import { bytesFromBase64, bytesToBase64 } from './androidLiveEntry.ts'
import { callPath } from './call/frames.ts'
import type { CallConnect, CallScope, ConnectedSocket } from './call/ports.ts'
import { parseOrigin } from './origin.ts'

export type AndroidSocketNative = {
    open(request: { id: string; url: string; headers: Record<string, string> }): Promise<{ id: string }>
    send(request: { id: string; text?: string; data?: string }): Promise<void>
    receive(id: string): Promise<{ done: boolean; text?: string | null; data?: string | null }>
    close(id: string): Promise<void>
}

const unavailable = 'Android call socket is unavailable on this host.'
const failed = 'The call could not be connected. Try again.'

let nextId = 0

/**
 * Authenticated scoped WebSocket for an Android live call.
 * Reads the bearer at connect time, never writes credentials to the URL,
 * refuses any URL outside the active space/thread call path, and sends no Origin header.
 */
export function createAndroidCallConnect(native: AndroidSocketNative | undefined): CallConnect {
    if (!usable(native)) {
        return async () => {
            throw new Error(unavailable)
        }
    }
    return (url, scope) => openAndroidCallSocket(native, url, scope)
}

async function openAndroidCallSocket(
    native: AndroidSocketNative,
    url: string,
    scope: CallScope,
): Promise<ConnectedSocket> {
    assertCallUrl(url, scope)
    if (!scope.current()) throw new Error('This request belongs to another space.')
    const headers = await socketHeaders(scope)
    if (!scope.current()) throw new Error('This request belongs to another space.')
    nextId += 1
    const id = `drover-android-socket-${nextId}`
    try {
        await native.open({ id, url, headers })
    } catch {
        await native.close(id).catch(() => {})
        throw new Error(failed)
    }
    if (!scope.current()) {
        await native.close(id).catch(() => {})
        throw new Error('This request belongs to another space.')
    }
    return bindConnectedSocket(native, id)
}

async function socketHeaders(scope: CallScope): Promise<Record<string, string>> {
    const headers: Record<string, string> = {}
    const bearer = await Promise.resolve(scope.bearer())
    if (bearer) {
        headers.Authorization = `Bearer ${bearer}`
        return headers
    }
    if (scope.mode === 'device') {
        const cookie = scope.cookie()
        if (cookie) headers.Cookie = cookie
    }
    return headers
}

function bindConnectedSocket(native: AndroidSocketNative, id: string): ConnectedSocket {
    let closed = false
    let subscribed = false
    const pending: Array<string | Uint8Array> = []
    const listener: {
        message: (data: string | Uint8Array) => void | Promise<void>
        close: () => void
    } = {
        message: () => {},
        close: () => {},
    }

    const finish = () => {
        if (closed) return
        closed = true
        void native.close(id).catch(() => {})
        if (subscribed) listener.close()
    }

    const pump = async () => {
        while (!closed) {
            let step: { done: boolean; text?: string | null; data?: string | null }
            try {
                step = await native.receive(id)
            } catch {
                finish()
                return
            }
            if (closed) return
            if (step.done) {
                finish()
                return
            }
            const data = decodeMessage(step)
            if (data === null) {
                finish()
                return
            }
            if (!subscribed) pending.push(data)
            else await listener.message(data)
        }
    }

    void pump()

    return {
        send(payload) {
            if (closed) return
            if (typeof payload === 'string') {
                void native.send({ id, text: payload }).catch(() => finish())
                return
            }
            void native.send({ id, data: bytesToBase64(payload) }).catch(() => finish())
        },
        close() {
            finish()
        },
        subscribe(next) {
            listener.message = next.message
            listener.close = next.close
            subscribed = true
            if (closed) {
                listener.close()
                return
            }
            for (const item of pending.splice(0)) void listener.message(item)
        },
    }
}

function decodeMessage(step: { text?: string | null; data?: string | null }): string | Uint8Array | null {
    if (typeof step.text === 'string') return step.text
    if (typeof step.data === 'string') {
        try {
            return bytesFromBase64(step.data)
        } catch {
            return null
        }
    }
    return null
}

function assertCallUrl(url: string, scope: CallScope) {
    const origin = parseOrigin(scope.origin)
    let parsed: URL
    try {
        parsed = new URL(url)
    } catch {
        throw new Error(failed)
    }
    const expected = origin.replace(/^http/, 'ws')
    if (parsed.origin !== expected) throw new Error(failed)
    if (parsed.username || parsed.password) throw new Error(failed)
    if (parsed.pathname !== callPath(scope.spaceId, scope.threadId)) throw new Error(failed)
}

function usable(native: AndroidSocketNative | null | undefined): native is AndroidSocketNative {
    return (
        typeof native?.open === 'function' &&
        typeof native.send === 'function' &&
        typeof native.receive === 'function' &&
        typeof native.close === 'function'
    )
}
