import { apiUrl } from './origin.ts'

export class ApiError extends Error {
    readonly status: number
    readonly refusal?: string
    /** The typed JSON body of a 409, such as the fresh list a person has to confirm. */
    readonly conflict?: unknown

    constructor(status: number, message: string, refusal?: string, conflict?: unknown) {
        super(message)
        this.name = 'ApiError'
        this.status = status
        if (refusal) this.refusal = refusal
        if (conflict !== undefined) this.conflict = conflict
    }
}

/** A body that is the text itself, not JSON. */
export class TextBody {
    readonly text: string
    readonly type: 'text/plain' | 'text/markdown'

    constructor(text: string, type: TextBody['type'] = 'text/plain') {
        this.text = text
        this.type = type
    }
}

export function isAbort(error: unknown): boolean {
    return error instanceof Error && error.name === 'AbortError'
}

/** A dropped connection or a server that is still starting. A refusal is not retried. */
export function isRetryable(error: unknown): boolean {
    return error instanceof ApiError ? error.status >= 500 : error instanceof TypeError
}

export type FetchHeaders = {
    get(name: string): string | null
    getSetCookie?(): string[]
}

export type ByteReader = {
    read(): Promise<{ done: boolean; value?: Uint8Array }>
    cancel(): Promise<void>
}

/** The fetch surface the client needs. React Native's own types omit streams, redirects, and Set-Cookie. */
export type FetchResponse = {
    ok: boolean
    status: number
    type: string
    headers: FetchHeaders
    text(): Promise<string>
    body?: { getReader?: () => ByteReader; cancel?: () => Promise<void> } | null
}

export type FetchLike = (
    url: string,
    init: {
        method: string
        headers: Headers
        body?: string
        redirect: 'manual'
        credentials: 'include' | 'omit'
        signal: AbortSignal
    },
) => Promise<FetchResponse>

export type HttpRequest = {
    origin: string
    path: string
    method: string
    body?: unknown
    bearer?: string | null
    cookie?: string | null
    antiforgery?: string | null
    accept?: string
    headers?: Record<string, string>
    credentials: 'include' | 'omit'
    fetch: FetchLike
    timeoutMs: number
    signal?: AbortSignal
    /** When set, the timeout stops once response headers arrive so a live stream can stay open. */
    stream?: boolean
}

export type HttpResult = { status: number; value: unknown; cookies: string[] }

type Gate = {
    signal: AbortSignal
    timedOut: () => boolean
    clearTimer: () => void
    release: () => void
}

export async function sendHttp(request: HttpRequest): Promise<HttpResult> {
    try {
        const opened = await openHttp(request)
        try {
            const cookies = setCookies(opened.response)
            if (opened.response.status === 204 || opened.response.status === 205) {
                await drain(opened.response)
                return { status: opened.response.status, value: undefined, cookies }
            }
            const text = await opened.response.text()
            if (!text) return { status: opened.response.status, value: undefined, cookies }
            try {
                return { status: opened.response.status, value: JSON.parse(text) as unknown, cookies }
            } catch {
                throw new Error('The server’s answer could not be read.')
            }
        } finally {
            opened.release()
        }
    } catch (error) {
        if (isAbort(error) && !request.signal?.aborted) throw new ApiError(0, 'The request ran out of time.')
        throw error
    }
}

export async function openHttp(
    request: HttpRequest,
): Promise<{ response: FetchResponse; release: () => void; cookies: string[] }> {
    const url = apiUrl(request.origin, request.path)
    const gate = link(request.timeoutMs, request.signal)
    let response: FetchResponse
    try {
        response = await request.fetch(url, {
            method: request.method,
            headers: headersOf(request),
            body: request.body === undefined ? undefined
                : request.body instanceof TextBody ? request.body.text : JSON.stringify(request.body),
            redirect: 'manual',
            credentials: request.credentials,
            signal: gate.signal,
        })
    } catch (error) {
        gate.release()
        if (gate.timedOut()) throw new ApiError(0, 'The request ran out of time.')
        if (isAbort(error)) throw error
        throw new Error('Couldn’t connect. Try again.')
    }
    if (response.type === 'opaqueredirect' || response.status === 0 || (response.status >= 300 && response.status < 400)) {
        await drain(response)
        gate.release()
        throw new ApiError(0, 'The server redirected the request.')
    }
    if (!response.ok) {
        try {
            if (/^\/api\/spaces\/[^/]+\/threads\/[^/]+\/private-inputs(?:\/|$)/.test(request.path)) {
                await drain(response)
                throw new ApiError(response.status, 'Couldn’t confirm the private request.')
            }
            throw await refusal(response)
        } finally {
            gate.release()
        }
    }
    // Headers arrived. A stream keeps the caller's abort and drops only the header deadline.
    if (request.stream) gate.clearTimer()
    return { response, release: gate.release, cookies: setCookies(response) }
}

function setCookies(response: FetchResponse): string[] {
    if (typeof response.headers.getSetCookie === 'function') return response.headers.getSetCookie()
    const combined = response.headers.get('set-cookie')
    return combined ? [combined] : []
}

async function drain(response: FetchResponse) {
    if (response.body?.cancel) {
        await response.body.cancel().catch(() => {})
        return
    }
    await response.text().catch(() => {})
}

function headersOf(request: HttpRequest): Headers {
    const headers = new Headers()
    headers.set('Accept', request.accept ?? 'application/json')
    if (request.body !== undefined) headers.set('Content-Type',
        request.body instanceof TextBody ? request.body.type + '; charset=utf-8' : 'application/json')
    // A native bearer skips the antiforgery check, so the token is not sent beside it.
    if (request.bearer) headers.set('Authorization', `Bearer ${request.bearer}`)
    else if (request.antiforgery) headers.set('X-XSRF-TOKEN', request.antiforgery)
    if (request.cookie) headers.set('Cookie', request.cookie)
    for (const [name, value] of Object.entries(request.headers ?? {})) headers.set(name, value)
    return headers
}

async function refusal(response: FetchResponse): Promise<ApiError> {
    const type = response.headers.get('content-type') ?? ''
    if (!type.includes('application/problem+json') && !type.includes('application/json')) {
        await drain(response)
        return new ApiError(response.status, `The server refused the request (${response.status}).`)
    }
    let value: unknown
    try {
        value = JSON.parse(await response.text()) as unknown
    } catch {
        return new ApiError(response.status, `The server refused the request (${response.status}).`)
    }
    const record = value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
    const title =
        typeof record.title === 'string' && record.title
            ? record.title
            : `The server refused the request (${response.status}).`
    const reason = typeof record.refusal === 'string' ? record.refusal : undefined
    const conflict = response.status === 409 && !type.includes('application/problem+json') ? value : undefined
    return new ApiError(response.status, title, reason, conflict)
}

function link(timeoutMs: number, caller?: AbortSignal): Gate {
    const linked = new AbortController()
    let expired = false
    const timer = setTimeout(() => {
        expired = true
        const expiredRequest = new Error('The request ran out of time.')
        expiredRequest.name = 'AbortError'
        linked.abort(expiredRequest)
    }, timeoutMs)
    const onCaller = () => linked.abort(caller?.reason)
    if (caller?.aborted) linked.abort(caller.reason)
    else caller?.addEventListener('abort', onCaller)
    let released = false
    return {
        signal: linked.signal,
        timedOut: () => expired,
        clearTimer() {
            clearTimeout(timer)
        },
        release() {
            if (released) return
            released = true
            clearTimeout(timer)
            caller?.removeEventListener('abort', onCaller)
        },
    }
}
