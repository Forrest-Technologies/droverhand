// Live sandbox screen transport. Frames and input reuse the snapshot screen shapes.
// Nothing here draws, retries a refused input, or keeps a picture after close.

import { assertLiveScreenUrl } from './liveScreenSocket.ts'
import { apiUrl } from './origin.ts'
import { pictureType, pictureUri } from './picture.ts'
import {
    type ScreenFrame,
    type ScreenInput,
    ScreenAccessProblem,
    screenHeight,
    screenInputOf,
    screenWidth,
} from './screenAccess.ts'
import type { Session } from './session.ts'
import { readSessionScope } from './sessionScope.ts'

export type LiveScreenSocket = {
    send(data: string | ArrayBuffer): void
    close(): void
    onopen: (() => void) | null
    onmessage: ((event: { data: unknown }) => void) | null
    onerror: (() => void) | null
    onclose: (() => void) | null
}

export type LiveScreenConnect = (url: string, headers: Record<string, string>) => Promise<LiveScreenSocket>

export type SandboxLiveScreen = {
    takeControl(): Promise<void>
    releaseControl(): Promise<void>
    input(event: ScreenInput | Record<string, unknown>): Promise<void>
    close(): void
}

export type SandboxLiveScreenOpen = {
    account: string
    space: string
    bot: string
    onFrame: (frame: ScreenFrame) => void
    onClose: (problem?: string) => void
    signal?: AbortSignal
    session?: Session
    connect?: LiveScreenConnect
}

const closedProblem = 'The screen connection closed.'
const lostControl = 'Take control of this screen before sending input.'
const lookAgain = 'Look at the screen again before using it.'
const unreadable = 'The screen message could not be read.'
const unreachable = 'The screen could not be reached.'
const didNotOpen = 'The screen did not open.'
const handshakeMs = 10_000
const pendingMs = 10_000
const maxPictureBytes = 16 * 1024 * 1024
const maxText = 8 * 1024

export async function sandboxLiveScreen(open: SandboxLiveScreenOpen): Promise<SandboxLiveScreen> {
    const session = open.session
    if (!session) throw new Error('Sign in before continuing.')
    const scope = readSessionScope(session)
    if (!scope) throw new Error('Choose a space first.')
    if (open.account !== scope.email && open.account !== scope.userId) {
        throw new Error('This request belongs to another account.')
    }
    if (open.space !== scope.spaceId) throw new Error('This request belongs to another space.')
    const path = `/api/spaces/${encodeURIComponent(open.space)}/bots/${encodeURIComponent(open.bot)}/sandbox/screen/stream`
    const http = apiUrl(scope.origin, path)
    const url = http.replace(/^http/, 'ws')
    assertLiveScreenUrl(url, scope.origin)
    const auth = await session.authorize(scope, 'GET')
    if (!auth) throw new Error('Sign in before continuing.')
    if (session.generation !== scope.generation) throw new Error('The session changed. Try again.')
    const headers: Record<string, string> = {}
    if (auth.bearer) headers.Authorization = `Bearer ${auth.bearer}`
    else if (auth.cookie) headers.Cookie = auth.cookie

    let abandoned = false
    const connecting = (open.connect ?? missingConnect)(url, headers).then((opened) => {
        if (abandoned || open.signal?.aborted || session.generation !== scope.generation) {
            try {
                opened.close()
            } catch {
                // Closing an already closed socket is a no-op.
            }
            throw new Error(closedProblem)
        }
        return opened
    })

    let socket: LiveScreenSocket
    try {
        socket = await withTimeout(connecting, handshakeMs, didNotOpen, () => {
            abandoned = true
        })
    } catch (error) {
        abandoned = true
        throw error instanceof Error ? error : new Error(unreachable)
    }

    let closed = false
    let ready = false
    let control = false
    let view = 0
    let latestView = ''
    let pendingWantedControl: boolean | null = null
    const pending = new Map<string, { resolve: () => void; reject: (error: Error) => void; timer: ReturnType<typeof setTimeout> }>()
    let readyWait: { resolve: () => void; reject: (error: Error) => void } | null = null

    const finish = (problem?: string) => {
        if (closed) return
        closed = true
        control = false
        readyWait?.reject(new Error(problem ?? closedProblem))
        readyWait = null
        for (const waiter of pending.values()) {
            clearTimeout(waiter.timer)
            waiter.reject(new Error(problem ?? closedProblem))
        }
        pending.clear()
        try {
            socket.close()
        } catch {
            // Closing an already closed socket is a no-op.
        }
        open.onClose(problem)
    }

    const waitFor = (kind: string) =>
        new Promise<void>((resolve, reject) => {
            if (closed) {
                reject(new Error(closedProblem))
                return
            }
            if (pending.has(kind)) {
                reject(new ScreenAccessProblem('The last screen request is still waiting.'))
                return
            }
            const timer = setTimeout(() => {
                pending.delete(kind)
                reject(new Error('The screen did not answer in time.'))
                finish('The screen did not answer in time.')
            }, pendingMs)
            pending.set(kind, { resolve, reject, timer })
        })

    const settle = (kind: string, error?: Error) => {
        const waiter = pending.get(kind)
        if (!waiter) return false
        pending.delete(kind)
        clearTimeout(waiter.timer)
        if (error) waiter.reject(error)
        else waiter.resolve()
        return true
    }

    socket.onmessage = (event) => {
        if (closed) return
        if (session.generation !== scope.generation) {
            finish('The session changed. Try again.')
            return
        }
        const data = event.data
        if (typeof data === 'string') {
            if (data.length > maxText) {
                finish(unreadable)
                return
            }
            let message: Record<string, unknown>
            try {
                message = JSON.parse(data) as Record<string, unknown>
            } catch {
                finish(unreadable)
                return
            }
            if (!message || typeof message !== 'object' || typeof message.type !== 'string') {
                finish(unreadable)
                return
            }
            if (message.type === 'ready') {
                if (ready) return
                ready = true
                readyWait?.resolve()
                readyWait = null
                return
            }
            if (!ready) {
                finish(didNotOpen)
                return
            }
            if (message.type === 'control') {
                const on = message.on === true
                if (pending.has('control')) {
                    const wanted = pendingWantedControl
                    if (wanted === true && !on) {
                        control = false
                        settle('control', new ScreenAccessProblem(safeText(message.text, 'Couldn’t take control of this screen.')))
                        return
                    }
                    if (wanted === false && on) {
                        settle('control', new ScreenAccessProblem('The screen control answer was unexpected.'))
                        finish('The screen control answer was unexpected.')
                        return
                    }
                    control = on
                    settle('control')
                    return
                }
                control = on
                if (!on && pending.has('input')) {
                    settle('input', new ScreenAccessProblem(lostControl))
                }
                return
            }
            if (message.type === 'ok') {
                if (!settle('input') && pending.size > 0) {
                    finish('The screen control answer was unexpected.')
                }
                return
            }
            if (message.type === 'error') {
                const error = new ScreenAccessProblem(safeText(message.text, unreadable))
                if (pending.has('input')) settle('input', error)
                else if (pending.has('control')) settle('control', error)
                else finish(error.message)
                return
            }
            if (message.type === 'notice') {
                finish(safeText(message.text, closedProblem))
                return
            }
            if (message.type === 'idle') return
            return
        }
        if (!ready) {
            finish(didNotOpen)
            return
        }
        const bytes = asBytes(data)
        if (!bytes || bytes.length < 6 || bytes[0] !== 0x02 || bytes.length > maxPictureBytes + 5) {
            finish('The screen frame could not be read.')
            return
        }
        const width = (bytes[1]! << 8) | bytes[2]!
        const height = (bytes[3]! << 8) | bytes[4]!
        const png = bytes.subarray(5)
        if (width < 1 || height < 1 || width > 8192 || height > 8192 || pictureType(png) !== 'image/png') {
            finish('The screen frame could not be read.')
            return
        }
        view += 1
        latestView = `${open.bot}.${view}`
        open.onFrame({
            screenshot: pictureUri({ type: 'image/png', bytes: png, width, height }),
            width: width || screenWidth,
            height: height || screenHeight,
            view: latestView,
        })
    }
    socket.onclose = () => finish()
    socket.onerror = () => finish(unreachable)

    if (open.signal) {
        if (open.signal.aborted) {
            finish()
            throw new Error(closedProblem)
        }
        open.signal.addEventListener('abort', () => finish(), { once: true })
    }

    try {
        await withTimeout(
            new Promise<void>((resolve, reject) => {
                socket.onopen = () => resolve()
                const previous = socket.onerror
                socket.onerror = () => {
                    previous?.()
                    reject(new Error(unreachable))
                }
                if (closed) reject(new Error(closedProblem))
            }),
            handshakeMs,
            didNotOpen,
            () => finish(didNotOpen),
        )
        await withTimeout(
            new Promise<void>((resolve, reject) => {
                if (ready) {
                    resolve()
                    return
                }
                readyWait = { resolve, reject }
                if (closed) reject(new Error(closedProblem))
            }),
            handshakeMs,
            didNotOpen,
            () => finish(didNotOpen),
        )
    } catch (error) {
        finish(error instanceof Error ? error.message : didNotOpen)
        throw error instanceof Error ? error : new Error(didNotOpen)
    }

    if (session.generation !== scope.generation) {
        finish('The session changed. Try again.')
        throw new Error('The session changed. Try again.')
    }

    const send = (body: Record<string, unknown>) => {
        if (closed) throw new Error(closedProblem)
        if (session.generation !== scope.generation) {
            finish('The session changed. Try again.')
            throw new Error('The session changed. Try again.')
        }
        socket.send(JSON.stringify(body))
    }

    return {
        async takeControl() {
            pendingWantedControl = true
            send({ type: 'control', on: true })
            try {
                await waitFor('control')
            } finally {
                pendingWantedControl = null
            }
        },
        async releaseControl() {
            pendingWantedControl = false
            send({ type: 'control', on: false })
            try {
                await waitFor('control')
            } finally {
                pendingWantedControl = null
            }
        },
        async input(event) {
            if (!control) throw new ScreenAccessProblem(lostControl)
            const record = event as Record<string, unknown>
            if (record.view !== undefined && record.view !== latestView) {
                throw new ScreenAccessProblem(lookAgain)
            }
            const body = screenInputOf(record)
            send({ type: 'input', ...body })
            await waitFor('input')
        },
        close() {
            finish()
        },
    }
}

function asBytes(data: unknown): Uint8Array | null {
    if (data instanceof Uint8Array) return data
    if (data instanceof ArrayBuffer) return new Uint8Array(data)
    return null
}

function safeText(value: unknown, fallback: string): string {
    if (typeof value !== 'string') return fallback
    const text = value.trim()
    if (!text || text.length > 240) return fallback
    return text
}

function missingConnect(): Promise<LiveScreenSocket> {
    return Promise.reject(new Error('This host has no WebSocket. Pass connect from the device session.'))
}

async function withTimeout<T>(
    work: Promise<T>,
    ms: number,
    message: string,
    onTimeout: () => void,
): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
        return await Promise.race([
            work,
            new Promise<T>((_, reject) => {
                timer = setTimeout(() => {
                    onTimeout()
                    reject(new Error(message))
                }, ms)
            }),
        ])
    } finally {
        if (timer) clearTimeout(timer)
    }
}
