import type { FetchLike, FetchResponse } from './http.ts'

export type AppleStreamingNative = {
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

const unavailable = 'Live Apple networking is unavailable on this host.'

let boundNative: AppleStreamingNative | null | undefined

/** Hosts that cannot rely on the native module proxy bind DroverHttp before the first request. */
export function bindAppleHttp(native: AppleStreamingNative | null | undefined) {
    boundNative = native ?? null
}

export function appleHttpNative(): AppleStreamingNative | undefined {
    if (boundNative !== undefined) return boundNative ?? undefined
    const host = globalThis as {
        nativeModuleProxy?: { DroverHttp?: AppleStreamingNative }
        __turboModuleProxy?: (name: string) => AppleStreamingNative | null
    }
    const proxy = host.nativeModuleProxy?.DroverHttp
    if (typeof proxy?.open === 'function' && typeof proxy.read === 'function' && typeof proxy.cancel === 'function') {
        return proxy
    }
    const turbo = host.__turboModuleProxy?.('DroverHttp')
    if (typeof turbo?.open === 'function' && typeof turbo.read === 'function' && typeof turbo.cancel === 'function') {
        return turbo
    }
    return undefined
}

/** Fetch port for ClientOptions.fetch. Fails closed when the Apple streaming module is missing. */
export const appleFetch: FetchLike = async (url, init) => createAppleStreamingFetch(appleHttpNative())(url, init)

export type AppleHttpInit = {
    method: string
    headers: Headers
    body?: string
    bodyBase64?: string
    redirect: 'manual'
    credentials: 'include' | 'omit'
    signal: AbortSignal
}

export function createAppleStreamingFetch(native: AppleStreamingNative | undefined): FetchLike {
    const send = createAppleNativeFetch(native)
    return (url, init) => send(url, init)
}

// All adapters share the native module’s request table, including file transfers.
let nextId = 0

export function createAppleNativeFetch(
    native: AppleStreamingNative | undefined,
): (url: string, init: AppleHttpInit) => Promise<FetchResponse> {
    if (typeof native?.open !== 'function' || typeof native.read !== 'function' || typeof native.cancel !== 'function') {
        throw new Error(unavailable)
    }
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
        let opened: Awaited<ReturnType<AppleStreamingNative['open']>>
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
