// Nonvisual transport for a person's interactive shell in a bot's sandbox.
// The server owns the session. This module only opens, types, resizes and closes.

import { apiUrl } from './origin.ts'

export type SandboxTerminalSocket = {
    send(data: string | Uint8Array): void
    close(): void
    onopen: (() => void) | null
    onmessage: ((event: { data: unknown }) => void) | null
    onerror: (() => void) | null
    onclose: (() => void) | null
}

export type SandboxTerminalConnect = (
    url: string,
    headers: Record<string, string>,
) => Promise<SandboxTerminalSocket>

export type SandboxTerminalRequest = (
    method: string,
    path: string,
    body?: unknown,
) => Promise<{ status: number; value: unknown }>

export type SandboxTerminalSession = {
    write(text: string): void
    resize(cols: number, rows: number): void
    close(): void
}

export type SandboxTerminalOpen = {
    account: string
    space: string
    bot: string
    onData: (text: string) => void
    onClose: (problem?: string) => void
    signal: AbortSignal
    origin?: string
    request?: SandboxTerminalRequest
    connect?: SandboxTerminalConnect
    bearer?: string | null
}

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const noTerminal = "This server's sandbox provider has no terminals."

export async function sandboxTerminal(options: SandboxTerminalOpen): Promise<SandboxTerminalSession> {
    const space = idOf(options.space, 'Choose a space.')
    const bot = idOf(options.bot, 'Choose a bot.')
    if (!options.account.trim()) throw new Error('Sign in first.')
    const origin = options.origin ?? currentOrigin()
    const request = options.request ?? browserRequest(origin, options.bearer ?? null)
    const connect = options.connect ?? browserConnect
    const path = '/api/spaces/' + encodeURIComponent(space) + '/bots/' + encodeURIComponent(bot) + '/sandbox'
    if (options.signal.aborted) throw abortError()

    const status = await request('GET', path)
    if (status.status === 403) throw new Error('Only owners and admins can use this sandbox.')
    if (status.status === 404) throw new Error('This bot is not here.')
    const terminal = record(status.value).terminal === true
    if (!terminal) {
        options.onClose(noTerminal)
        throw new Error(noTerminal)
    }

    const listed = await request('GET', path + '/terminals')
    if (listed.status === 409) {
        const problem = problemOf(listed.value) ?? noTerminal
        options.onClose(problem)
        throw new Error(problem)
    }
    if (listed.status !== 200 || !Array.isArray(listed.value)) {
        throw new Error('The terminal list could not be read.')
    }
    let terminalId = newestId(listed.value)
    if (!terminalId) {
        const opened = await request('POST', path + '/terminals', { columns: 80, rows: 24 })
        if (opened.status === 409) {
            const problem = problemOf(opened.value) ?? noTerminal
            options.onClose(problem)
            throw new Error(problem)
        }
        if (opened.status !== 201) throw new Error('The terminal could not be opened.')
        terminalId = text(record(opened.value).terminalId)
    }

    const socketUrl = websocketUrl(origin, path + '/terminals/' + encodeURIComponent(terminalId) + '/stream')
    const headers: Record<string, string> = {}
    if (options.bearer) headers.authorization = 'Bearer ' + options.bearer
    const socket = await connect(socketUrl, headers)
    let closed = false
    const finish = (problem?: string) => {
        if (closed) return
        closed = true
        options.onClose(problem)
    }
    const abort = () => {
        socket.close()
        finish()
    }
    options.signal.addEventListener('abort', abort, { once: true })
    socket.onmessage = event => {
        if (typeof event.data === 'string') {
            const payload = parseControl(event.data)
            if (payload?.type === 'notice' && typeof payload.text === 'string') options.onData(payload.text)
            if (payload?.type === 'exit') finish()
            return
        }
        const bytes = asBytes(event.data)
        if (bytes) options.onData(decodeUtf8(bytes))
    }
    socket.onclose = () => finish()
    socket.onerror = () => finish('The terminal connection failed.')

    return {
        write(text: string) {
            if (closed) return
            socket.send(encodeUtf8(text))
        },
        resize(cols: number, rows: number) {
            if (closed) return
            socket.send(JSON.stringify({ type: 'resize', columns: cols, rows }))
        },
        close() {
            options.signal.removeEventListener('abort', abort)
            socket.close()
            finish()
        },
    }
}

function newestId(rows: unknown[]): string | null {
    for (let index = rows.length - 1; index >= 0; index -= 1) {
        const row = rows[index]
        if (row && typeof row === 'object' && !Array.isArray(row) && typeof (row as { terminalId?: unknown }).terminalId === 'string') {
            return (row as { terminalId: string }).terminalId
        }
    }
    return null
}

function idOf(value: string, missing: string): string {
    if (!uuidPattern.test(value)) throw new Error(missing)
    return value
}

function record(value: unknown): Record<string, unknown> {
    return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function text(value: unknown): string {
    if (typeof value !== 'string' || !value) throw new Error('The terminal could not be opened.')
    return value
}

function problemOf(value: unknown): string | null {
    const title = record(value).title
    return typeof title === 'string' && title ? title : null
}

function parseControl(value: string): { type?: unknown; text?: unknown } | null {
    try {
        const parsed: unknown = JSON.parse(value)
        return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
            ? (parsed as { type?: unknown; text?: unknown })
            : null
    } catch {
        return null
    }
}

function asBytes(value: unknown): Uint8Array | null {
    if (value instanceof Uint8Array) return value
    if (value instanceof ArrayBuffer) return new Uint8Array(value)
    return null
}

function currentOrigin(): string {
    const location = (globalThis as { location?: { origin?: string } }).location
    if (!location?.origin) throw new Error('The server address is needed to open a terminal.')
    return location.origin
}

function websocketUrl(origin: string, path: string): string {
    const http = apiUrl(origin, path)
    return http.replace(/^http/, 'ws')
}

function browserRequest(origin: string, bearer: string | null): SandboxTerminalRequest {
    return async (method, path, body) => {
        const headers = new Headers({ accept: 'application/json' })
        if (bearer) headers.set('authorization', 'Bearer ' + bearer)
        if (body !== undefined) headers.set('content-type', 'application/json')
        const response = await fetch(apiUrl(origin, path), {
            method,
            headers,
            body: body === undefined ? undefined : JSON.stringify(body),
            credentials: 'include',
        })
        const value = response.status === 204 ? null : await response.json().catch(() => null)
        return { status: response.status, value }
    }
}

function browserConnect(url: string): Promise<SandboxTerminalSocket> {
    const Socket = (globalThis as { WebSocket?: new (address: string) => SandboxTerminalSocket }).WebSocket
    if (!Socket) return Promise.reject(new Error('This host has no WebSocket.'))
    return new Promise((resolve, reject) => {
        const socket = new Socket(url)
        socket.onopen = () => resolve(socket)
        socket.onerror = () => reject(new Error('The terminal could not be connected.'))
    })
}

function encodeUtf8(text: string): Uint8Array {
    const Encoder = (globalThis as { TextEncoder?: new () => { encode(value: string): Uint8Array } }).TextEncoder
    if (!Encoder) throw new Error('This host cannot write terminal input.')
    return new Encoder().encode(text)
}

function decodeUtf8(bytes: Uint8Array): string {
    const Decoder = (globalThis as { TextDecoder?: new () => { decode(value?: Uint8Array): string } }).TextDecoder
    if (!Decoder) {
        let text = ''
        for (const value of bytes) text += String.fromCharCode(value)
        return text
    }
    return new Decoder().decode(bytes)
}

function abortError(): Error {
    const error = new Error('The terminal was closed.')
    error.name = 'AbortError'
    return error
}
