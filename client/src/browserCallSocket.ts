import { callPath } from './call/frames.ts'
import type { CallConnect, CallScope, ConnectedSocket } from './call/ports.ts'
import { browserCallSocket, type BrowserWebSocketConstructor } from './call/socket.ts'
import { parseOrigin } from './origin.ts'

const failed = 'The call could not be connected. Try again.'
const wrongScope = 'This request belongs to another space.'

export type BrowserCallSocketOptions = {
    pageOrigin: string
    webSocket?: BrowserWebSocketConstructor
}

/** True when this browser host can open a WebSocket. */
export function browserSocketAvailable(webSocket?: BrowserWebSocketConstructor): boolean {
    const ctor = webSocket ?? (globalThis as { WebSocket?: unknown }).WebSocket
    return typeof ctor === 'function'
}

/**
 * Same-origin browser WebSocket for one live call.
 * Refuses any URL that leaves the page origin or the signed-in thread's call route,
 * and relies on the browser's same-origin session cookie and Origin header.
 */
export function createBrowserCallConnect(options: BrowserCallSocketOptions): CallConnect {
    const pageOrigin = parseOrigin(options.pageOrigin)
    return async (url: string, scope: CallScope): Promise<ConnectedSocket> => {
        if (scope.mode !== 'browser') throw new Error(failed)
        assertBrowserCallUrl(url, pageOrigin, scope)
        if (!scope.current()) throw new Error(wrongScope)
        const connected = await browserCallSocket(url, options.webSocket)
        if (!scope.current()) {
            connected.close()
            throw new Error(wrongScope)
        }
        return connected
    }
}

function assertBrowserCallUrl(url: string, pageOrigin: string, scope: CallScope) {
    let scopeOrigin: string
    let parsed: URL
    try {
        scopeOrigin = parseOrigin(scope.origin)
        parsed = new URL(url)
    } catch {
        throw new Error(failed)
    }
    if (scopeOrigin !== pageOrigin) throw new Error(failed)
    const expected = pageOrigin.replace(/^http/, 'ws')
    if (parsed.origin !== expected) throw new Error(failed)
    if (parsed.username || parsed.password) throw new Error(failed)
    if (parsed.pathname !== callPath(scope.spaceId, scope.threadId)) throw new Error(failed)
}
