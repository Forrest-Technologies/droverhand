// Nonvisual transport for a person's interactive shell in a bot's sandbox.
// The server owns the session. This module only opens, types, resizes and closes.
// Credentials, origin, HTTP and the socket come from the signed-in session, never from the caller.

import { isUuid } from './chatCards.ts'
import { ApiError } from './http.ts'
import { apiUrl } from './origin.ts'
import type { Session } from './session.ts'
import { readSessionScope, type SessionScope } from './sessionScope.ts'

export type SandboxTerminalNative = {
    open(request: { id: string; url: string; headers: Record<string, string> }): Promise<{ id: string }>
    send(request: { id: string; text?: string; data?: string }): Promise<void>
    receive(id: string): Promise<{ done: boolean; text?: string | null; data?: string | null }>
    close(id: string): Promise<void>
}

export type SandboxTerminalSocket = {
    send(data: string | Uint8Array): void
    close(): void
    onopen: (() => void) | null
    onmessage: ((event: { data: unknown }) => void) | null
    onerror: (() => void) | null
    onclose: (() => void) | null
}

export type SandboxTerminalSession = {
    write(text: string): void
    resize(cols: number, rows: number): void
    close(): void
}

export type SandboxTerminalOpen = {
    bot: string
    onData: (text: string) => void
    onClose: (problem?: string) => void
    signal: AbortSignal
}

export type SandboxTerminalBind = {
    session: Session
    native?: SandboxTerminalNative | null
    timeoutMs?: number
}

const noTerminal = "This server's sandbox provider has no terminals."
const closedProblem = 'The terminal connection closed.'
const failedProblem = 'The terminal connection failed.'
const staleProblem = 'The session changed. Try again.'
const maxWriteBytes = 64 * 1024
const maxFrameBytes = 256 * 1024
const handshakeMs = 10_000

type Held = { terminalId: string }

export function createSandboxTerminals(bind: SandboxTerminalBind) {
    const held = new Map<string, Held>()
    const live = new Set<SandboxTerminalSession>()
    let chain = Promise.resolve()

    function closeAll() {
        held.clear()
        for (const session of [...live]) session.close()
        live.clear()
    }

    return {
        closeAll,
        async open(open: SandboxTerminalOpen): Promise<SandboxTerminalSession> {
            const scope = requireScope(bind.session)
            const run = chain.then(() => openTerminal(bind, held, live, open, scope))
            chain = run.then(
                () => {},
                () => {},
            )
            return run
        },
    }
}

async function openTerminal(
    bind: SandboxTerminalBind,
    held: Map<string, Held>,
    live: Set<SandboxTerminalSession>,
    open: SandboxTerminalOpen,
    scope: SessionScope,
): Promise<SandboxTerminalSession> {
    const bot = idOf(open.bot, 'Choose a bot.')
    if (open.signal.aborted) throw abortError()
    const timeoutMs = Math.min(bind.timeoutMs ?? handshakeMs, handshakeMs)
    const path = '/api/spaces/' + encodeURIComponent(scope.spaceId) + '/bots/' + encodeURIComponent(bot) + '/sandbox'

    const status = await request(bind.session, scope, open.signal, 'GET', path)
    if (status.status === 403) throw new Error('Only owners and admins can use this sandbox.')
    if (status.status === 404) throw new Error('This bot is not here.')
    if (status.status !== 200) throw problem(status, 'The sandbox could not be read.')
    if (record(status.value).terminal !== true) {
        open.onClose(noTerminal)
        throw new Error(noTerminal)
    }

    const terminalId = await chooseTerminal(bind.session, scope, open, held, bot, path)
    const stream = path + '/terminals/' + encodeURIComponent(terminalId) + '/stream'
    const socketUrl = websocketUrl(scope.origin, stream)
    const socket = await connectSocket(bind, scope, socketUrl, open.signal, timeoutMs)
    try {
        assertLive(bind.session, scope, open.signal)
        await waitReady(socket, open.signal, timeoutMs)
        assertLive(bind.session, scope, open.signal)
    } catch (error) {
        socket.close()
        throw error
    }

    held.set(bot, { terminalId })
    const decoder = utf8Decoder()
    let closed = false
    const finish = (problemText?: string) => {
        if (closed) return
        closed = true
        live.delete(handle)
        open.signal.removeEventListener('abort', abort)
        try {
            const rest = decoder.flush()
            if (rest) open.onData(rest)
        } catch {
            // A decoder flush after close cannot keep the session open.
        }
        try {
            socket.close()
        } catch {
            // Closing an already closed socket is a no-op.
        }
        open.onClose(problemText)
    }
    const abort = () => finish()
    const handle: SandboxTerminalSession = {
        write(text: string) {
            if (closed) return
            if (!sameScope(bind.session, scope)) {
                finish(staleProblem)
                return
            }
            const bytes = encodeUtf8(text)
            if (bytes.byteLength > maxWriteBytes) throw new Error('That terminal input is too long.')
            socket.send(bytes)
        },
        resize(cols: number, rows: number) {
            if (closed) return
            if (!sameScope(bind.session, scope)) {
                finish(staleProblem)
                return
            }
            if (!Number.isInteger(cols) || !Number.isInteger(rows) || cols < 20 || cols > 500 || rows < 5 || rows > 200) {
                throw new Error('Choose a terminal size.')
            }
            socket.send(JSON.stringify({ type: 'resize', columns: cols, rows }))
        },
        close() {
            finish()
        },
    }
    live.add(handle)
    open.signal.addEventListener('abort', abort, { once: true })
    socket.onmessage = event => {
        if (closed) return
        if (!sameScope(bind.session, scope)) {
            finish(staleProblem)
            return
        }
        void readMessage(event.data, decoder, open, finish)
    }
    socket.onclose = () => finish()
    socket.onerror = () => finish(failedProblem)
    if (open.signal.aborted || !sameScope(bind.session, scope)) {
        finish(open.signal.aborted ? undefined : staleProblem)
        throw open.signal.aborted ? abortError() : new Error(staleProblem)
    }
    return handle
}

async function chooseTerminal(
    session: Session,
    scope: SessionScope,
    open: SandboxTerminalOpen,
    held: Map<string, Held>,
    bot: string,
    path: string,
): Promise<string> {
    const remembered = held.get(bot)?.terminalId
    if (remembered) {
        const listed = await request(session, scope, open.signal, 'GET', path + '/terminals')
        if (listed.status === 409) {
            const text = problemOf(listed.value) ?? noTerminal
            open.onClose(text)
            throw new Error(text)
        }
        if (listed.status !== 200 || !Array.isArray(listed.value)) {
            throw new Error('The terminal list could not be read.')
        }
        if (listed.value.some(row => record(row).terminalId === remembered)) return remembered
        held.delete(bot)
    }
    const opened = await request(session, scope, open.signal, 'POST', path + '/terminals', { columns: 80, rows: 24 })
    if (opened.status === 409) {
        const text = problemOf(opened.value) ?? noTerminal
        open.onClose(text)
        throw new Error(text)
    }
    if (opened.status !== 201) throw new Error('The terminal could not be opened.')
    return terminalIdOf(record(opened.value).terminalId)
}

async function request(
    session: Session,
    scope: SessionScope,
    signal: AbortSignal,
    method: string,
    path: string,
    body?: unknown,
): Promise<{ status: number; value: unknown }> {
    assertLive(session, scope, signal)
    try {
        const result = await session.request(method, path, body)
        assertLive(session, scope, signal)
        return { status: result.status, value: result.value }
    } catch (error) {
        assertLive(session, scope, signal)
        if (error instanceof ApiError) return { status: error.status, value: { title: error.message } }
        throw error
    }
}

async function connectSocket(
    bind: SandboxTerminalBind,
    scope: SessionScope,
    url: string,
    signal: AbortSignal,
    timeoutMs: number,
): Promise<SandboxTerminalSocket> {
    assertLive(bind.session, scope, signal)
    if (url.includes('@') || /[?&](access_token|token|bearer|authorization)=/i.test(url)) {
        throw new Error('The terminal could not be connected.')
    }
    const auth = await bind.session.authorize(scope, 'GET')
    assertLive(bind.session, scope, signal)
    if (!auth) throw new Error('Sign in before continuing.')
    const headers: Record<string, string> = {}
    if (auth.bearer) headers.Authorization = 'Bearer ' + auth.bearer
    else if (auth.cookie) headers.Cookie = auth.cookie
    if (bind.session.mode === 'device' || headers.Authorization || headers.Cookie) {
        const native = nativeOf(bind.native)
        if (!native) throw new Error('This host cannot open a signed-in terminal socket.')
        return connectNative(native, url, headers, signal, timeoutMs)
    }
    if (headers.Authorization || headers.Cookie) {
        throw new Error('This host cannot open a signed-in terminal socket.')
    }
    return connectBrowser(url, signal, timeoutMs)
}

function nativeOf(explicit: SandboxTerminalNative | null | undefined): SandboxTerminalNative | undefined {
    if (explicit === null) return undefined
    if (usableNative(explicit)) return explicit
    const host = globalThis as {
        nativeModuleProxy?: { DroverSocket?: SandboxTerminalNative }
        NativeModules?: { DroverSocket?: SandboxTerminalNative }
        __turboModuleProxy?: (name: string) => SandboxTerminalNative | null
    }
    const proxy = host.nativeModuleProxy?.DroverSocket ?? host.NativeModules?.DroverSocket
    if (usableNative(proxy)) return proxy
    const turbo = host.__turboModuleProxy?.('DroverSocket')
    return usableNative(turbo) ? turbo : undefined
}

function connectBrowser(url: string, signal: AbortSignal, timeoutMs: number): Promise<SandboxTerminalSocket> {
    const Socket = (globalThis as unknown as { WebSocket?: new (address: string) => SandboxTerminalSocket & { binaryType: string } })
        .WebSocket
    if (!Socket) return Promise.reject(new Error('This host has no WebSocket.'))
    return new Promise((resolve, reject) => {
        let socket: SandboxTerminalSocket & { binaryType: string }
        try {
            socket = new Socket(url)
        } catch {
            reject(new Error('The terminal could not be connected.'))
            return
        }
        socket.binaryType = 'arraybuffer'
        const queued = queueSocket(socket)
        let settled = false
        const timer = setTimeout(() => fail(new Error('The terminal did not open.')), timeoutMs)
        const onAbort = () => fail(abortError())
        const fail = (error: Error) => {
            if (settled) return
            settled = true
            clearTimeout(timer)
            signal.removeEventListener('abort', onAbort)
            try {
                queued.close()
            } catch {
                // Closing a socket that never opened is a no-op.
            }
            reject(error)
        }
        if (signal.aborted) {
            fail(abortError())
            return
        }
        signal.addEventListener('abort', onAbort, { once: true })
        socket.onopen = () => {
            if (settled) {
                queued.close()
                return
            }
            settled = true
            clearTimeout(timer)
            signal.removeEventListener('abort', onAbort)
            resolve(queued)
        }
        queued.onerror = () => fail(new Error('The terminal could not be connected.'))
        queued.onclose = () => fail(new Error('The terminal could not be connected.'))
    })
}

function queueSocket(socket: SandboxTerminalSocket): SandboxTerminalSocket {
    const pending: { data: unknown }[] = []
    let message: ((event: { data: unknown }) => void) | null = null
    let error: (() => void) | null = null
    let close: (() => void) | null = null
    let sawError = false
    let sawClose = false
    socket.onmessage = event => {
        if (message) message(event)
        else pending.push(event)
    }
    socket.onerror = () => {
        sawError = true
        error?.()
    }
    socket.onclose = () => {
        sawClose = true
        close?.()
    }
    return {
        send: data => socket.send(data),
        close: () => socket.close(),
        onopen: null,
        get onmessage() {
            return message
        },
        set onmessage(next) {
            message = next
            if (message) for (const event of pending.splice(0)) message(event)
        },
        get onerror() {
            return error
        },
        set onerror(next) {
            error = next
            if (error && sawError) error()
        },
        get onclose() {
            return close
        },
        set onclose(next) {
            close = next
            if (close && sawClose) close()
        },
    }
}

async function connectNative(
    native: SandboxTerminalNative,
    url: string,
    headers: Record<string, string>,
    signal: AbortSignal,
    timeoutMs: number,
): Promise<SandboxTerminalSocket> {
    if ('Origin' in headers || 'origin' in headers) throw new Error('The terminal could not be connected.')
    const id = 'drover-terminal-' + Math.random().toString(16).slice(2)
    let closed = false
    const socket: SandboxTerminalSocket = {
        send(data) {
            if (closed) return
            if (typeof data === 'string') {
                void native.send({ id, text: data }).catch(() => socket.onclose?.())
                return
            }
            void native.send({ id, data: bytesToBase64(data) }).catch(() => socket.onclose?.())
        },
        close() {
            if (closed) return
            closed = true
            void native.close(id).catch(() => {})
            socket.onclose?.()
        },
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
    }
    const opened = native.open({ id, url, headers })
    try {
        await withTimeout(opened, timeoutMs, signal, 'The terminal did not open.')
    } catch (error) {
        socket.close()
        throw error
    }
    const pump = async () => {
        while (!closed) {
            let step: { done: boolean; text?: string | null; data?: string | null }
            try {
                step = await native.receive(id)
            } catch {
                socket.onerror?.()
                socket.close()
                return
            }
            if (closed) return
            if (step.done) {
                socket.close()
                return
            }
            if (typeof step.text === 'string') {
                socket.onmessage?.({ data: step.text })
                continue
            }
            if (typeof step.data === 'string') {
                try {
                    socket.onmessage?.({ data: bytesFromBase64(step.data) })
                } catch {
                    socket.onerror?.()
                    socket.close()
                    return
                }
                continue
            }
            socket.close()
            return
        }
    }
    void pump()
    return queueSocket(socket)
}

function waitReady(socket: SandboxTerminalSocket, signal: AbortSignal, timeoutMs: number): Promise<void> {
    return new Promise((resolve, reject) => {
        let settled = false
        const timer = setTimeout(() => fail(new Error('The terminal did not open.')), timeoutMs)
        const onAbort = () => fail(abortError())
        const fail = (error: Error) => {
            if (settled) return
            settled = true
            clearTimeout(timer)
            signal.removeEventListener('abort', onAbort)
            reject(error)
        }
        if (signal.aborted) {
            fail(abortError())
            return
        }
        signal.addEventListener('abort', onAbort, { once: true })
        socket.onmessage = event => {
            if (typeof event.data !== 'string') {
                fail(new Error('The terminal did not open.'))
                return
            }
            const payload = parseControl(event.data)
            if (payload?.type === 'ready') {
                if (settled) return
                settled = true
                clearTimeout(timer)
                signal.removeEventListener('abort', onAbort)
                socket.onmessage = null
                resolve()
                return
            }
            fail(new Error('The terminal did not open.'))
        }
        socket.onerror = () => fail(new Error(failedProblem))
        socket.onclose = () => fail(new Error(closedProblem))
    })
}

async function readMessage(
    data: unknown,
    decoder: ReturnType<typeof utf8Decoder>,
    open: SandboxTerminalOpen,
    finish: (problem?: string) => void,
) {
    if (typeof data === 'string') {
        const payload = parseControl(data)
        if (payload?.type === 'notice' && typeof payload.text === 'string') {
            open.onData(boundText(payload.text))
            return
        }
        if (payload?.type === 'exit') {
            finish()
            return
        }
        if (payload?.type === 'ready') return
        finish('The terminal message could not be read.')
        return
    }
    const bytes = await asBytes(data)
    if (!bytes) {
        finish('The terminal message could not be read.')
        return
    }
    if (bytes.byteLength > maxFrameBytes) {
        finish('The terminal output was too large.')
        return
    }
    const text = decoder.push(bytes)
    if (text) open.onData(text)
}

function utf8Decoder() {
    const Decoder = (
        globalThis as {
            TextDecoder?: new () => { decode(value?: Uint8Array, options?: { stream?: boolean }): string }
        }
    ).TextDecoder
    if (!Decoder) throw new Error('This host cannot read terminal output.')
    const decoder = new Decoder()
    return {
        push(bytes: Uint8Array) {
            return decoder.decode(bytes, { stream: true })
        },
        flush() {
            return decoder.decode()
        },
    }
}

async function asBytes(value: unknown): Promise<Uint8Array | null> {
    if (value instanceof Uint8Array) return value
    if (value instanceof ArrayBuffer) return new Uint8Array(value)
    const blob = value as { arrayBuffer?: () => Promise<ArrayBuffer>; size?: number }
    if (blob && typeof blob.arrayBuffer === 'function') {
        if (typeof blob.size === 'number' && blob.size > maxFrameBytes) return new Uint8Array(maxFrameBytes + 1)
        return new Uint8Array(await blob.arrayBuffer())
    }
    return null
}

function requireScope(session: Session): SessionScope {
    const scope = readSessionScope(session)
    if (!scope) throw new Error(session.person ? 'Choose a space first.' : 'Sign in before continuing.')
    return scope
}

function sameScope(session: Session, scope: SessionScope): boolean {
    const current = readSessionScope(session)
    return (
        !!current &&
        current.origin === scope.origin &&
        current.userId === scope.userId &&
        current.spaceId === scope.spaceId &&
        current.generation === scope.generation
    )
}

function assertLive(session: Session, scope: SessionScope, signal: AbortSignal) {
    if (signal.aborted) throw abortError()
    if (!sameScope(session, scope)) throw new Error(staleProblem)
}

function idOf(value: string, missing: string): string {
    if (!isUuid(value)) throw new Error(missing)
    return value
}

function terminalIdOf(value: unknown): string {
    if (typeof value !== 'string' || !value || value.length > 200 || /[/?#\\]/.test(value)) {
        throw new Error('The terminal could not be opened.')
    }
    return value
}

function record(value: unknown): Record<string, unknown> {
    return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function problemOf(value: unknown): string | null {
    const title = record(value).title
    return typeof title === 'string' && title ? title : null
}

function problem(result: { status: number; value: unknown }, fallback: string): Error {
    return new Error(problemOf(result.value) ?? fallback)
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

function websocketUrl(origin: string, path: string): string {
    const http = apiUrl(origin, path)
    return http.replace(/^http/, 'ws')
}

function encodeUtf8(text: string): Uint8Array {
    const Encoder = (globalThis as { TextEncoder?: new () => { encode(value: string): Uint8Array } }).TextEncoder
    if (!Encoder) throw new Error('This host cannot write terminal input.')
    return new Encoder().encode(text)
}

function boundText(text: string): string {
    return text.length > maxFrameBytes ? text.slice(0, maxFrameBytes) : text
}

function usableNative(native: SandboxTerminalNative | null | undefined): native is SandboxTerminalNative {
    return (
        typeof native?.open === 'function' &&
        typeof native.send === 'function' &&
        typeof native.receive === 'function' &&
        typeof native.close === 'function'
    )
}

async function withTimeout<T>(work: Promise<T>, timeoutMs: number, signal: AbortSignal, message: string): Promise<T> {
    if (signal.aborted) throw abortError()
    let timer: ReturnType<typeof setTimeout> | undefined
    let onAbort: (() => void) | undefined
    try {
        return await Promise.race([
            work,
            new Promise<T>((_, reject) => {
                timer = setTimeout(() => reject(new Error(message)), timeoutMs)
                onAbort = () => reject(abortError())
                signal.addEventListener('abort', onAbort, { once: true })
            }),
        ])
    } finally {
        if (timer) clearTimeout(timer)
        if (onAbort) signal.removeEventListener('abort', onAbort)
    }
}

function abortError(): Error {
    const error = new Error('The terminal was closed.')
    error.name = 'AbortError'
    return error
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
        throw new Error('The terminal message could not be read.')
    }
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    const clean = value.replace(/=+$/, '')
    const out = new Uint8Array((clean.length * 3) >> 2)
    let buffer = 0
    let bits = 0
    let written = 0
    for (const char of clean) {
        const index = alphabet.indexOf(char)
        if (index < 0) throw new Error('The terminal message could not be read.')
        buffer = (buffer << 6) | index
        bits += 6
        if (bits >= 8) {
            bits -= 8
            out[written] = (buffer >> bits) & 0xff
            written += 1
        }
    }
    return out
}
