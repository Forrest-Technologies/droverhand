import http from 'node:http'
import { createAndroidAttachmentFetch } from '../../src/androidAttachmentFetch.ts'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from '../../src/androidLiveEntry.ts'

/** In-memory stand-in for the Android secure-storage port. */
export function androidStorage(sessionOnly = false) {
    const values = new Map()
    return {
        values,
        async status() {
            return { available: !sessionOnly, sessionOnly }
        },
        async get(key) {
            return values.get(key) ?? null
        },
        async set(key, value) {
            values.set(key, value)
        },
        async remove(key) {
            values.delete(key)
        },
        async clearPrefix(prefix) {
            for (const key of Array.from(values.keys())) {
                if (key.startsWith(prefix)) values.delete(key)
            }
        },
    }
}

export function liveAndroidTransport(storage, native) {
    return createAndroidEntryTransport({
        live: true,
        secureStorage: storage,
        pickFile: async () => {
            throw new Error('Live Android chat must not open the sample file picker.')
        },
        fetch: createAndroidStreamingFetch(native),
        attachmentFetch: createAndroidAttachmentFetch(native),
    })
}

/** Speaks the DroverHttp promise contract: open/read/cancel, base64 chunks, separate Set-Cookie values. */
export function createAndroidHttpPort({ chunkBytes = 11 } = {}) {
    const calls = new Map()
    const seen = []
    return {
        seen,
        async open(request) {
            seen.push({
                id: request.id,
                method: request.method,
                url: request.url,
                headers: { ...request.headers },
                body: request.body,
                bodyBase64: request.bodyBase64,
            })
            const url = new URL(request.url)
            const exchange = await send(url, request)
            calls.set(request.id, exchange)
            return {
                id: request.id,
                status: exchange.status,
                headers: exchange.headers,
                setCookies: exchange.setCookies,
            }
        },
        async read(id) {
            const exchange = calls.get(id)
            if (!exchange) throw new Error('The response could not be read.')
            if (exchange.cancelled) throw new Error('The request was cancelled.')
            const chunk = await exchange.pull(chunkBytes)
            if (chunk == null) {
                calls.delete(id)
                return { done: true }
            }
            return { done: false, chunk: Buffer.from(chunk).toString('base64') }
        },
        async cancel(id) {
            const exchange = calls.get(id)
            calls.delete(id)
            exchange?.cancel()
        },
    }
}

function send(url, request) {
    return new Promise((resolve, reject) => {
        const req = http.request(
            {
                hostname: url.hostname,
                port: url.port,
                path: `${url.pathname}${url.search}`,
                method: request.method,
                headers: request.headers,
            },
            (res) => {
                const chunks = []
                let ended = false
                let pending = null
                const wake = () => {
                    if (!pending) return
                    const next = pending
                    pending = null
                    next()
                }
                res.on('data', (chunk) => {
                    chunks.push(chunk)
                    wake()
                })
                res.on('end', () => {
                    ended = true
                    wake()
                })
                res.on('error', () => {
                    ended = true
                    wake()
                })
                const headers = {}
                for (const [name, value] of Object.entries(res.headers)) {
                    if (name.toLowerCase() === 'set-cookie' || value == null) continue
                    headers[name] = Array.isArray(value) ? value.join(', ') : String(value)
                }
                const rawCookies = res.headers['set-cookie']
                const setCookies = Array.isArray(rawCookies) ? rawCookies.slice() : rawCookies ? [rawCookies] : []
                resolve({
                    status: res.statusCode ?? 0,
                    headers,
                    setCookies,
                    cancelled: false,
                    cancel() {
                        this.cancelled = true
                        req.destroy()
                        res.destroy()
                        wake()
                    },
                    async pull(limit) {
                        if (this.cancelled) throw new Error('The request was cancelled.')
                        while (chunks.length === 0 && !ended) {
                            await new Promise((done) => {
                                pending = done
                            })
                            if (this.cancelled) throw new Error('The request was cancelled.')
                        }
                        if (chunks.length === 0) return null
                        const next = chunks[0]
                        if (next.length <= limit) {
                            chunks.shift()
                            return next
                        }
                        chunks[0] = next.subarray(limit)
                        return next.subarray(0, limit)
                    },
                })
            },
        )
        req.on('error', reject)
        if (request.bodyBase64) req.write(Buffer.from(request.bodyBase64, 'base64'))
        else if (request.body) req.write(request.body)
        req.end()
    })
}
