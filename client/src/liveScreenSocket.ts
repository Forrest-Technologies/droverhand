// Authenticated sockets for a live sandbox screen. Browser cookies stay on the
// page origin. A device uses the existing native socket, which does not follow
// redirects or send Origin. Credentials never travel to another origin.

import { parseOrigin } from './origin.ts'
import type { LiveScreenConnect, LiveScreenSocket } from './sandboxLiveScreen.ts'

export type LiveScreenSocketNative = {
    open(request: { id: string; url: string; headers: Record<string, string> }): Promise<{ id: string }>
    send(request: { id: string; text?: string; data?: string }): Promise<void>
    receive(id: string): Promise<{ done: boolean; text?: string | null; data?: string | null }>
    close(id: string): Promise<void>
}

export type BrowserLiveScreenSocket = LiveScreenSocket & { binaryType: string }

export type BrowserLiveScreenConstructor = new (address: string) => BrowserLiveScreenSocket

const unreachable = 'The screen could not be reached.'
const missingSocket = 'This host has no WebSocket. Pass connect from the device session.'
const signedInHost = 'This host cannot open a signed-in screen socket. Pass connect from the device session.'
const screenPath = /^\/api\/spaces\/[^/]+\/bots\/[^/]+\/sandbox\/screen\/stream$/

let nextNativeId = 0

/** Same-origin browser socket. The page cookie jar authenticates; script never sets Cookie. */
export function createBrowserLiveScreenConnect(
    pageOrigin: string,
    webSocket?: BrowserLiveScreenConstructor,
): LiveScreenConnect {
    const origin = parseOrigin(pageOrigin)
    return async (url, headers) => {
        assertLiveScreenUrl(url, origin)
        if (headers.Authorization || headers.Cookie || headers.Origin) throw new Error(signedInHost)
        const Socket =
            webSocket ?? (globalThis as unknown as { WebSocket?: BrowserLiveScreenConstructor }).WebSocket
        if (!Socket) throw new Error(missingSocket)
        const socket = new Socket(url)
        socket.binaryType = 'arraybuffer'
        return socket
    }
}

/**
 * Device socket over the existing native port. The bearer or cookie is read by
 * the caller and placed only on this origin's handshake.
 */
export function createNativeLiveScreenConnect(
    native: LiveScreenSocketNative | undefined,
    origin: string,
): LiveScreenConnect {
    const expected = parseOrigin(origin)
    return async (url, headers) => {
        assertLiveScreenUrl(url, expected)
        if (!usable(native)) throw new Error(missingSocket)
        if (headers.Origin) throw new Error(unreachable)
        nextNativeId += 1
        const id = `drover-screen-${nextNativeId}`
        try {
            await native.open({ id, url, headers: deviceHeaders(headers) })
        } catch {
            await native.close(id).catch(() => {})
            throw new Error(unreachable)
        }
        return bindNativeSocket(native, id)
    }
}

export function assertLiveScreenUrl(url: string, origin: string): void {
    let parsed: URL
    let expected: string
    try {
        if (!/^wss?:/.test(url)) throw new Error(unreachable)
        expected = parseOrigin(origin)
        // React Native's URL reads the parts of an HTTP address only. For ws and wss it finds no origin.
        parsed = new URL(url.replace(/^ws/, 'http'))
    } catch {
        throw new Error(unreachable)
    }
    if (parsed.username || parsed.password) throw new Error(unreachable)
    if (parsed.origin !== expected) throw new Error(unreachable)
    if (parsed.search || parsed.hash) throw new Error(unreachable)
    if (!screenPath.test(parsed.pathname)) throw new Error(unreachable)
}

function deviceHeaders(headers: Record<string, string>): Record<string, string> {
    const next: Record<string, string> = {}
    if (headers.Authorization) next.Authorization = headers.Authorization
    else if (headers.Cookie) next.Cookie = headers.Cookie
    return next
}

function bindNativeSocket(native: LiveScreenSocketNative, id: string): LiveScreenSocket {
    let closed = false
    const pending: unknown[] = []
    const socket: LiveScreenSocket = {
        send(data) {
            if (closed) return
            if (typeof data === 'string') {
                void native.send({ id, text: data }).catch(() => finish())
                return
            }
            void native.send({ id, data: bytesToBase64(new Uint8Array(data)) }).catch(() => finish())
        },
        close() {
            finish()
        },
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
    }

    const finish = () => {
        if (closed) return
        closed = true
        void native.close(id).catch(() => {})
        socket.onclose?.()
    }

    const deliver = (data: unknown) => {
        if (closed) return
        if (!socket.onmessage) {
            pending.push(data)
            return
        }
        socket.onmessage({ data })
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
            const data = decodeNative(step)
            if (data === null) {
                finish()
                return
            }
            deliver(data)
        }
    }

    setTimeout(() => {
        if (closed) return
        socket.onopen?.()
        for (const item of pending.splice(0)) deliver(item)
        void pump()
    }, 0)
    return socket
}

function decodeNative(step: { text?: string | null; data?: string | null }): string | ArrayBuffer | null {
    if (typeof step.text === 'string') return step.text
    if (typeof step.data === 'string') {
        try {
            const bytes = bytesFromBase64(step.data)
            return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer
        } catch {
            return null
        }
    }
    return null
}

function usable(native: LiveScreenSocketNative | undefined): native is LiveScreenSocketNative {
    return (
        typeof native?.open === 'function' &&
        typeof native.send === 'function' &&
        typeof native.receive === 'function' &&
        typeof native.close === 'function'
    )
}

function bytesToBase64(bytes: Uint8Array): string {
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

function bytesFromBase64(value: string): Uint8Array {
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
