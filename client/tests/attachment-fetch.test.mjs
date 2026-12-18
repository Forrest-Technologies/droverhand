import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createBoundedAttachmentFetch } from '../src/attachmentFetch.ts'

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
