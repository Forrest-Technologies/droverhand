import { ApiError, isAbort, isRetryable, type FetchResponse } from './http.ts'
import { isTerminalRunStatus } from './runStatus.ts'

export type SseFrame = { id?: string; event?: string; data: string }

export type RunEnvelope = {
    seq: number
    runId: string
    type: string
    data: string
    createdAt?: string
}

const terminal = new Set(['run.completed', 'run.failed', 'run.cancelled'])

/** Pulls complete SSE frames out of a chunk, keeping a trailing partial frame for the next chunk. */
export function takeFrames(buffer: string): { frames: SseFrame[]; rest: string } {
    const held = buffer.endsWith('\r') ? '\r' : ''
    const text = buffer.slice(0, buffer.length - held.length).replace(/\r\n/g, '\n').replace(/\r/g, '\n')
    const frames: SseFrame[] = []
    let rest = text
    let split = rest.indexOf('\n\n')
    while (split >= 0) {
        const frame = frameFrom(rest.slice(0, split))
        if (frame) frames.push(frame)
        rest = rest.slice(split + 2)
        split = rest.indexOf('\n\n')
    }
    return { frames, rest: rest + held }
}

export function readEnvelope(frame: SseFrame): RunEnvelope | null {
    let value: unknown
    try {
        value = JSON.parse(frame.data) as unknown
    } catch {
        return null
    }
    if (!value || typeof value !== 'object') return null
    const record = value as Record<string, unknown>
    const seq = sequence(record.seq)
    const runId = typeof record.runId === 'string' ? record.runId : ''
    const type = typeof record.type === 'string' ? record.type : frame.event
    if (seq === null || !runId || !type) return null
    const data = typeof record.data === 'string' ? record.data : JSON.stringify(record.data ?? {})
    const createdAt = typeof record.createdAt === 'string' ? record.createdAt : undefined
    return { seq, runId, type, data, createdAt }
}

export type LiveSignal = { kind: string; threadId?: string; runId?: string; messageId?: string }

/** A signal frame is one hint. Comments and malformed payloads are ignored. There is no replay cursor. */
export function readSignal(frame: SseFrame): LiveSignal | null {
    let value: unknown
    try {
        value = JSON.parse(frame.data) as unknown
    } catch {
        return null
    }
    if (!value || typeof value !== 'object') return null
    const record = value as Record<string, unknown>
    const kind = typeof record.kind === 'string' && record.kind ? record.kind : frame.event
    if (!kind) return null
    const signal: LiveSignal = { kind }
    if (typeof record.threadId === 'string' && record.threadId) signal.threadId = record.threadId
    if (typeof record.runId === 'string' && record.runId) signal.runId = record.runId
    if (typeof record.messageId === 'string' && record.messageId) signal.messageId = record.messageId
    return signal
}

export function isTerminal(type: string): boolean {
    return terminal.has(type)
}

/** Half a second, doubling until ten, then back to the start after a frame arrives. Matches Drover.Client.Streaming.Backoff. */
export function backoffDelay(attempt: number): number {
    return Math.min(10_000, 500 * 2 ** attempt)
}

export function delay(ms: number, signal: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
        if (signal.aborted) {
            reject(abortError(signal))
            return
        }
        const timer = setTimeout(() => {
            signal.removeEventListener('abort', onAbort)
            resolve()
        }, ms)
        const onAbort = () => {
            clearTimeout(timer)
            reject(abortError(signal))
        }
        signal.addEventListener('abort', onAbort, { once: true })
    })
}

/** Three missed 15-second heartbeats. A keep-alive comment counts as life. */
export const streamIdleMs = 45_000

export type FollowRun = {
    rootRunId: string
    afterSeq: number
    signal: AbortSignal
    open: (lastSeq: number, signal: AbortSignal) => Promise<FetchResponse>
    readRun: (signal: AbortSignal) => Promise<{ status: string; lastEventSeq: number; reason?: string } | null>
    onEvent: (event: RunEnvelope) => void
    onConnection: (reconnecting: boolean) => void
    sleep?: (ms: number, signal: AbortSignal) => Promise<void>
    idleMs?: number
}

/**
 * Reads one run's events, reconnects with Last-Event-ID, and drops a seq at or below the last one handed out.
 * The caller sees every event once. The stream ends when the root run does.
 */
export async function followRun(options: FollowRun): Promise<{ status: string; reason?: string }> {
    const sleep = options.sleep ?? delay
    let last = options.afterSeq
    let attempt = 0
    let connected = false
    while (!options.signal.aborted) {
        let response: FetchResponse
        try {
            response = await options.open(last, options.signal)
        } catch (error) {
            if (isAbort(error)) throw error
            if (!isRetryable(error)) throw error
            options.onConnection(true)
            await sleep(backoffDelay(attempt), options.signal)
            attempt += 1
            continue
        }
        if (connected) options.onConnection(false)
        connected = true
        const done: { event?: RunEnvelope } = {}
        try {
            await readBody(response, options.signal, options.idleMs ?? streamIdleMs, (event) => {
                if (event.seq <= last) return false
                last = event.seq
                attempt = 0
                options.onEvent(event)
                if (event.runId !== options.rootRunId || !isTerminal(event.type)) return false
                done.event = event
                return true
            })
        } catch (error) {
            if (isAbort(error)) throw error
            if (error instanceof ApiError && !isRetryable(error)) throw error
            if (error instanceof Error && error.message === 'This host cannot read a text stream.') throw error
            options.onConnection(true)
            await sleep(backoffDelay(attempt), options.signal)
            attempt += 1
            continue
        }
        if (done.event) return finish(done.event)
        const run = await options.readRun(options.signal).catch(() => null)
        if (run && isTerminalRunStatus(run.status) && run.lastEventSeq <= last) {
            return { status: run.status, reason: run.reason }
        }
        options.onConnection(true)
        await sleep(backoffDelay(attempt), options.signal)
        attempt += 1
    }
    throw abortError(options.signal)
}

export type FollowSignals = {
    signal: AbortSignal
    open: (signal: AbortSignal) => Promise<FetchResponse>
    onSignal: (signal: LiveSignal) => void
    sleep?: (ms: number, signal: AbortSignal) => Promise<void>
    idleMs?: number
}

/**
 * Reads the space signal stream until the caller aborts it. A dropped connection has no cursor:
 * the next open starts fresh, and the caller hears `reconnected` so it can fetch again.
 * A refusal is not retried.
 */
export async function followSignals(options: FollowSignals): Promise<void> {
    const sleep = options.sleep ?? delay
    let attempt = 0
    try {
        while (!options.signal.aborted) {
            let response: FetchResponse
            try {
                response = await options.open(options.signal)
            } catch (error) {
                if (isAbort(error) || options.signal.aborted) return
                if (!isRetryable(error)) throw error
                options.onSignal({ kind: 'reconnected' })
                await sleep(backoffDelay(attempt), options.signal)
                attempt += 1
                continue
            }
            try {
                await readFrames(response, options.signal, options.idleMs ?? streamIdleMs, (frame) => {
                    const signal = readSignal(frame)
                    if (!signal) return false
                    attempt = 0
                    options.onSignal(signal)
                    return false
                })
            } catch (error) {
                if (isAbort(error) || options.signal.aborted) return
                if (error instanceof ApiError && !isRetryable(error)) throw error
                if (error instanceof Error && error.message === 'This host cannot read a text stream.') throw error
                options.onSignal({ kind: 'reconnected' })
                await sleep(backoffDelay(attempt), options.signal)
                attempt += 1
                continue
            }
            if (options.signal.aborted) return
            options.onSignal({ kind: 'reconnected' })
            await sleep(backoffDelay(attempt), options.signal)
            attempt += 1
        }
    } catch (error) {
        if (isAbort(error) || options.signal.aborted) return
        throw error
    }
}

async function readBody(
    response: FetchResponse,
    signal: AbortSignal,
    idleMs: number,
    onEvent: (event: RunEnvelope) => boolean,
): Promise<void> {
    await readFrames(response, signal, idleMs, (frame) => {
        const event = readEnvelope(frame)
        if (!event) return false
        return onEvent(event)
    })
}

async function readFrames(
    response: FetchResponse,
    signal: AbortSignal,
    idleMs: number,
    onFrame: (frame: SseFrame) => boolean,
): Promise<void> {
    if (!response.body?.getReader) throw new Error('This host cannot read a text stream.')
    const reader = response.body.getReader()
    const decoder = textDecoder()
    let buffer = ''
    let stop = false
    try {
        while (!stop) {
            const step = await readOrIdle(reader, idleMs, signal)
            if (step.done) break
            buffer += decoder.decode(step.value, { stream: true })
            const taken = takeFrames(buffer)
            buffer = taken.rest
            for (const frame of taken.frames) {
                stop = onFrame(frame)
                if (stop) break
            }
        }
    } finally {
        await reader.cancel().catch(() => {})
    }
    if (signal.aborted) throw abortError(signal)
}

async function readOrIdle(
    reader: { read(): Promise<{ done: boolean; value?: Uint8Array }>; cancel(): Promise<void> },
    idleMs: number,
    signal: AbortSignal,
): Promise<{ done: boolean; value?: Uint8Array }> {
    if (!(idleMs > 0)) return reader.read()
    let timer: ReturnType<typeof setTimeout> | undefined
    const idle = new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
            const error = new Error('The event stream went silent.')
            error.name = 'TimeoutError'
            reject(error)
        }, idleMs)
    })
    const reading = reader.read()
    try {
        return await Promise.race([reading, idle])
    } catch (error) {
        void reading.catch(() => {})
        if (error instanceof Error && error.name === 'TimeoutError') {
            await reader.cancel().catch(() => {})
            throw error
        }
        throw error
    } finally {
        if (timer) clearTimeout(timer)
        if (signal.aborted) await reader.cancel().catch(() => {})
    }
}

function finish(event: RunEnvelope): { status: string; reason?: string } {
    let payload: unknown
    try {
        payload = JSON.parse(event.data) as unknown
    } catch {
        payload = undefined
    }
    const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
    const status = typeof record.status === 'string' ? record.status : event.type.slice('run.'.length)
    return { status, reason: textReason(record) }
}

function textReason(record: Record<string, unknown>): string | undefined {
    if (typeof record.reason === 'string' && record.reason) return record.reason
    const error = record.error
    if (error && typeof error === 'object' && typeof (error as { message?: unknown }).message === 'string') {
        const message = (error as { message: string }).message
        if (message) return message
    }
    return undefined
}

function sequence(value: unknown): number | null {
    if (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0) return value
    if (typeof value === 'string' && /^\d+$/.test(value)) {
        const parsed = Number(value)
        if (Number.isSafeInteger(parsed)) return parsed
    }
    return null
}

function frameFrom(block: string): SseFrame | null {
    let id: string | undefined
    let event: string | undefined
    const data: string[] = []
    let sawData = false
    for (const line of block.split('\n')) {
        if (!line || line.startsWith(':')) continue
        const mark = line.indexOf(':')
        const field = mark === -1 ? line : line.slice(0, mark)
        const value = mark === -1 ? '' : line.slice(mark + 1).replace(/^ /, '')
        if (field === 'data') {
            sawData = true
            data.push(value)
        } else if (field === 'id') id = value
        else if (field === 'event') event = value
    }
    if (!sawData) return null
    return { id, event, data: data.join('\n') }
}

function textDecoder(): { decode(input?: Uint8Array, options?: { stream?: boolean }): string } {
    const codec = (globalThis as { TextDecoder?: new () => { decode(input?: Uint8Array, options?: { stream?: boolean }): string } })
        .TextDecoder
    if (!codec) throw new Error('This host cannot read a text stream.')
    return new codec()
}

function abortError(signal: AbortSignal): Error {
    if (signal.reason instanceof Error) return signal.reason
    const error = new Error('The operation was aborted.')
    error.name = 'AbortError'
    return error
}
