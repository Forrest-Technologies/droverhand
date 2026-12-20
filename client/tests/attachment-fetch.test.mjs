import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import http from 'node:http'
import { resolve } from 'node:path'
import { attachmentMaxBytes, createBoundedAttachmentFetch } from '../src/attachmentFetch.ts'

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function raw(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => resolve(Buffer.concat(chunks)))
        req.on('error', reject)
    })
}

function uploadBody(bytes) {
    let offset = 0
    return {
        length: bytes.byteLength,
        async next() {
            if (offset >= bytes.byteLength) return null
            const chunk = bytes.subarray(offset, offset + 2)
            offset += chunk.byteLength
            return chunk
        },
    }
}

test('bounded fetch posts pulled bytes with a declared length and reads a capped body', async () => {
    const seen = []
    const server = await listen(async (req, res) => {
        const body = await raw(req)
        seen.push({
            method: req.method,
            url: req.url,
            length: req.headers['content-length'],
            type: req.headers['content-type'],
            body,
        })
        if (req.method === 'POST') {
            res.writeHead(201, { 'content-type': 'application/json' })
            res.end('{"ok":true}')
            return
        }
        res.writeHead(200, {
            'content-type': 'application/octet-stream',
            'content-length': '4',
            'content-disposition': 'attachment',
        })
        res.end(Buffer.from([9, 8, 7, 6]))
    })
    const fetch = createBoundedAttachmentFetch()
    const signal = new AbortController().signal
    try {
        const posted = await fetch(`${server.origin}/api/upload`, {
            method: 'POST',
            headers: new Headers({ 'Content-Type': 'application/octet-stream' }),
            body: uploadBody(new Uint8Array([1, 2, 3])),
            redirect: 'manual',
            credentials: 'omit',
            signal,
        })
        assert.equal(posted.status, 201)
        assert.equal(await posted.text(), '{"ok":true}')
        assert.equal(seen[0].length, '3')
        assert.deepEqual(seen[0].body, Buffer.from([1, 2, 3]))

        const downloaded = await fetch(`${server.origin}/api/file`, {
            method: 'GET',
            headers: new Headers({ Accept: '*/*' }),
            redirect: 'manual',
            credentials: 'omit',
            signal,
        })
        assert.deepEqual(await downloaded.bytes(4, signal), new Uint8Array([9, 8, 7, 6]))
        const again = await fetch(`${server.origin}/api/file`, {
            method: 'GET',
            headers: new Headers({ Accept: '*/*' }),
            redirect: 'manual',
            credentials: 'omit',
            signal,
        })
        await assert.rejects(again.bytes(3, signal), /larger than the limit/)
    } finally {
        await server.close()
    }
})

test('bounded fetch leaves a redirect for the caller and honours abort', async () => {
    const server = await listen(async (req, res) => {
        if (req.url === '/api/go') {
            res.writeHead(302, { location: '/api/next' })
            res.end()
            return
        }
        res.writeHead(200, { 'content-type': 'text/plain' })
        res.end('followed')
    })
    const fetch = createBoundedAttachmentFetch()
    try {
        const redirected = await fetch(`${server.origin}/api/go`, {
            method: 'GET',
            headers: new Headers(),
            redirect: 'manual',
            credentials: 'omit',
            signal: new AbortController().signal,
        })
        assert.equal(redirected.status === 302 || redirected.type === 'opaqueredirect' || redirected.status === 0, true)
        assert.notEqual(await redirected.text().catch(() => ''), 'followed')

        const hanging = http.createServer(() => {})
        await new Promise((resolve) => hanging.listen(0, '127.0.0.1', resolve))
        const origin = `http://127.0.0.1:${hanging.address().port}`
        const controller = new AbortController()
        const pending = fetch(`${origin}/api/slow`, {
            method: 'GET',
            headers: new Headers(),
            redirect: 'manual',
            credentials: 'omit',
            signal: controller.signal,
        })
        controller.abort()
        await assert.rejects(pending, (error) => error.name === 'AbortError')
        hanging.closeAllConnections()
        await new Promise((resolve) => hanging.close(resolve))
    } finally {
        await server.close()
    }
})

test('bounded fetch sends a bounded Uint8Array without streaming duplex and never retries writes', async () => {
    const payload = Uint8Array.from([0x00, 0xff, 0x80, 0xc3, 0x28, 0x0a, 0x7f, 0xfe, 0x01, 0x00])
    const seen = []
    const bounded = createBoundedAttachmentFetch(async (url, init) => {
        seen.push({
            url,
            method: init.method,
            body: init.body,
            hasDuplex: 'duplex' in init && init.duplex !== undefined,
            redirect: init.redirect,
            length: init.headers.get('content-length'),
        })
        if (url.endsWith('/fail')) throw new TypeError('network down')
        return {
            ok: true,
            status: 201,
            type: 'basic',
            headers: new Headers({ 'content-type': 'application/json' }),
            text: async () => '{"ok":true}',
        }
    })
    const signal = new AbortController().signal

    const posted = await bounded('http://127.0.0.1:4000/api/upload', {
        method: 'POST',
        headers: new Headers({ 'Content-Type': 'application/octet-stream' }),
        body: uploadBody(payload),
        redirect: 'manual',
        credentials: 'include',
        signal,
    })
    assert.equal(posted.status, 201)
    assert.equal(seen.length, 1)
    assert.equal(seen[0].body instanceof Uint8Array, true)
    assert.deepEqual(seen[0].body, payload)
    assert.equal(seen[0].hasDuplex, false)
    assert.equal(seen[0].redirect, 'manual')
    assert.equal(seen[0].length, String(payload.byteLength))

    // Empty binary body still pulls once and sends an empty Uint8Array with Content-Length 0.
    let emptyPulls = 0
    await bounded('http://127.0.0.1:4000/api/empty', {
        method: 'POST',
        headers: new Headers({ 'Content-Type': 'application/octet-stream' }),
        body: {
            length: 0,
            async next() {
                emptyPulls += 1
                return null
            },
        },
        redirect: 'manual',
        credentials: 'include',
        signal,
    })
    assert.equal(emptyPulls, 1)
    assert.equal(seen[1].body instanceof Uint8Array, true)
    assert.equal(seen[1].body.byteLength, 0)
    assert.equal(seen[1].length, '0')
    assert.equal(seen[1].hasDuplex, false)

    // String JSON bodies pass through untouched without duplex.
    await bounded('http://127.0.0.1:4000/api/json', {
        method: 'POST',
        headers: new Headers({ 'Content-Type': 'application/json' }),
        body: '{"grant":"abc"}',
        redirect: 'manual',
        credentials: 'include',
        signal,
    })
    assert.equal(seen[2].body, '{"grant":"abc"}')
    assert.equal(seen[2].hasDuplex, false)

    // Write failures are never retried.
    await assert.rejects(
        () =>
            bounded('http://127.0.0.1:4000/api/fail', {
                method: 'POST',
                headers: new Headers({ 'Content-Type': 'application/octet-stream' }),
                body: uploadBody(payload),
                redirect: 'manual',
                credentials: 'include',
                signal,
            }),
        /network down/,
    )
    assert.equal(seen.filter((entry) => entry.url.endsWith('/fail')).length, 1)
})

test('bounded fetch enforces upload size bounds, length integrity, and abort before calling fetch', async () => {
    let calls = 0
    const bounded = createBoundedAttachmentFetch(async () => {
        calls += 1
        return {
            ok: true,
            status: 201,
            type: 'basic',
            headers: new Headers(),
            text: async () => '',
        }
    })
    const signal = new AbortController().signal

    // Declared length over the cap fails before reading a single chunk.
    let reads = 0
    await assert.rejects(
        () =>
            bounded('http://127.0.0.1:4000/api/upload', {
                method: 'POST',
                headers: new Headers(),
                body: {
                    length: attachmentMaxBytes + 1,
                    async next() {
                        reads += 1
                        return null
                    },
                },
                redirect: 'manual',
                credentials: 'omit',
                signal,
            }),
        /larger than the limit/,
    )
    assert.equal(reads, 0)
    assert.equal(calls, 0)

    // Stream exceeding declared length fails before fetch.
    await assert.rejects(
        () =>
            bounded('http://127.0.0.1:4000/api/upload', {
                method: 'POST',
                headers: new Headers(),
                body: {
                    length: 2,
                    async next() {
                        return new Uint8Array([1, 2, 3])
                    },
                },
                redirect: 'manual',
                credentials: 'omit',
                signal,
            }),
        /larger than the limit/,
    )

    // Short stream failing to reach declared length fails before fetch.
    let shortDone = false
    await assert.rejects(
        () =>
            bounded('http://127.0.0.1:4000/api/upload', {
                method: 'POST',
                headers: new Headers(),
                body: {
                    length: 4,
                    async next() {
                        if (shortDone) return null
                        shortDone = true
                        return new Uint8Array([1, 2])
                    },
                },
                redirect: 'manual',
                credentials: 'omit',
                signal,
            }),
        /could not be read/,
    )

    // Pre-aborted signal rejects before reading or posting.
    const preAborted = new AbortController()
    preAborted.abort()
    await assert.rejects(
        () =>
            bounded('http://127.0.0.1:4000/api/upload', {
                method: 'POST',
                headers: new Headers(),
                body: uploadBody(new Uint8Array([1, 2])),
                redirect: 'manual',
                credentials: 'omit',
                signal: preAborted.signal,
            }),
        (error) => error.name === 'AbortError',
    )

    // Abort mid-read rejects immediately without posting.
    const midAbort = new AbortController()
    let readStarted
    const started = new Promise((resolve) => {
        readStarted = resolve
    })
    const pending = bounded('http://127.0.0.1:4000/api/upload', {
        method: 'POST',
        headers: new Headers(),
        body: {
            length: 4,
            next() {
                readStarted()
                return new Promise(() => {})
            },
        },
        redirect: 'manual',
        credentials: 'omit',
        signal: midAbort.signal,
    })
    await started
    midAbort.abort()
    await assert.rejects(pending, (error) => error.name === 'AbortError')
    assert.equal(calls, 0)
})

test('attachmentFetch and browserFetch do not use streaming request bodies', () => {
    for (const rel of ['../src/attachmentFetch.ts', '../src/browserFetch.ts']) {
        const source = readFileSync(resolve(import.meta.dirname, rel), 'utf8')
        assert.doesNotMatch(source, /ReadableStream/)
        assert.doesNotMatch(source, /\bduplex\b/)
    }
})
