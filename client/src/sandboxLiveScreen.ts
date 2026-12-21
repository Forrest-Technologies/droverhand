// Live sandbox screen transport. Frames and input reuse the snapshot screen shapes.
// Nothing here draws, retries a refused input, or keeps a picture after close.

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
    const auth = await session.authorize(scope, 'GET')
    if (!auth) throw new Error('Sign in before continuing.')
    const headers: Record<string, string> = {}
    if (auth.bearer) headers.Authorization = `Bearer ${auth.bearer}`
    else if (auth.cookie) headers.Cookie = auth.cookie

    const socket = await (open.connect ?? browserConnect)(url, headers)
    let closed = false
    let control = false
    let view = 0
    const pending = new Map<string, { resolve: () => void; reject: (error: Error) => void }>()

    const finish = (problem?: string) => {
        if (closed) return
        closed = true
        control = false
        for (const waiter of pending.values()) waiter.reject(new Error(problem ?? closedProblem))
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
            pending.set(kind, { resolve, reject })
        })

    const settle = (kind: string, error?: Error) => {
        const waiter = pending.get(kind)
        if (!waiter) return
        pending.delete(kind)
        if (error) waiter.reject(error)
        else waiter.resolve()
    }

    socket.onmessage = (event) => {
        if (closed) return
        const data = event.data
        if (typeof data === 'string') {
            let message: Record<string, unknown>
            try {
                message = JSON.parse(data) as Record<string, unknown>
            } catch {
                finish('The screen message could not be read.')
                return
            }
            if (message.type === 'ready') return
            if (message.type === 'control') {
                control = message.on === true
                settle('control')
                return
            }
            if (message.type === 'ok') {
                settle('input')
                return
            }
            if (message.type === 'error' && typeof message.text === 'string') {
                const error = new ScreenAccessProblem(message.text)
                if (pending.has('input')) settle('input', error)
                else if (pending.has('control')) settle('control', error)
                return
            }
            return
        }
        const bytes = asBytes(data)
        if (!bytes || bytes.length < 6 || bytes[0] !== 0x02) return
        const width = (bytes[1]! << 8) | bytes[2]!
        const height = (bytes[3]! << 8) | bytes[4]!
        const png = bytes.subarray(5)
        if (pictureType(png) !== 'image/png') return
        view += 1
        open.onFrame({
            screenshot: pictureUri({ type: 'image/png', bytes: png, width, height }),
            width: width || screenWidth,
            height: height || screenHeight,
            view: `${open.bot}.${view}`,
        })
    }
    socket.onclose = () => finish()
    socket.onerror = () => finish('The screen could not be reached.')

    if (open.signal) {
        if (open.signal.aborted) {
            finish()
            throw new Error(closedProblem)
        }
        open.signal.addEventListener('abort', () => finish(), { once: true })
    }

    await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('The screen did not open.')), 10_000)
        socket.onopen = () => {
            clearTimeout(timer)
            resolve()
        }
        const previous = socket.onerror
        socket.onerror = () => {
            clearTimeout(timer)
            previous?.()
            reject(new Error('The screen could not be reached.'))
        }
    })

    const send = (body: Record<string, unknown>) => {
        if (closed) throw new Error(closedProblem)
        socket.send(JSON.stringify(body))
    }

    return {
        async takeControl() {
            send({ type: 'control', on: true })
            await waitFor('control')
        },
        async releaseControl() {
            send({ type: 'control', on: false })
            await waitFor('control')
        },
        async input(event) {
            if (!control) throw new ScreenAccessProblem(lostControl)
            const body = screenInputOf(event as Record<string, unknown>)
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

async function browserConnect(url: string, headers: Record<string, string>): Promise<LiveScreenSocket> {
    const Socket = (globalThis as unknown as { WebSocket?: new (address: string) => LiveScreenSocket }).WebSocket
    if (!Socket) throw new Error('This host has no WebSocket. Pass connect from the device session.')
    if (headers.Authorization) {
        throw new Error('This host cannot open a signed-in screen socket. Pass connect from the device session.')
    }
    return new Socket(url)
}
