import { spawn } from 'node:child_process'
import http from 'node:http'
import assert from 'node:assert/strict'
import { createAppleAttachmentFetch } from '../../../src/appleAttachmentFetch.ts'
import { createAppleStreamingFetch } from '../../../src/appleFetch.ts'

const helper = process.argv[2]
if (!helper) {
    throw new Error('Pass the compiled DroverHttpOnce helper.')
}

const payload = Uint8Array.from([0x00, 0xff, 0x80, 0xc3, 0x28, 0x0a, 0x7f, 0xfe, 0x01, 0x00])

function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    return new Promise((resolve) => {
        server.listen(0, '127.0.0.1', () => {
            resolve({
                origin: `http://127.0.0.1:${server.address().port}`,
                close: () =>
                    new Promise((done) => {
                        server.closeAllConnections()
                        server.close(() => done())
                    }),
            })
        })
    })
}

function raw(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => resolve(Buffer.concat(chunks)))
        req.on('error', reject)
    })
}

function nativeFromHelper() {
    const pending = new Map()
    return {
        async open(request) {
            const child = spawn(helper, [], { stdio: ['pipe', 'pipe', 'pipe'] })
            const stdout = []
            const stderr = []
            child.stdout.on('data', (chunk) => stdout.push(chunk))
            child.stderr.on('data', (chunk) => stderr.push(chunk))
            const finished = new Promise((resolve, reject) => {
                child.on('error', reject)
                child.on('close', (code) => {
                    const text = Buffer.concat(stdout).toString('utf8').trim()
                    if (!text) {
                        reject(new Error(Buffer.concat(stderr).toString('utf8') || 'The request could not be opened.'))
                        return
                    }
                    const parsed = JSON.parse(text)
                    if (parsed.error) {
                        reject(new Error(parsed.error))
                        return
                    }
                    if (code !== 0) {
                        reject(new Error('The request could not be opened.'))
                        return
                    }
                    resolve(parsed)
                })
            })
            child.stdin.end(
                JSON.stringify({
                    url: request.url,
                    method: request.method,
                    headers: request.headers,
                    body: request.body,
                    bodyBase64: request.bodyBase64,
                }),
            )
            const result = await finished
            pending.set(request.id, {
                status: result.status,
                headers: result.headers ?? {},
                setCookies: result.setCookies ?? [],
                chunk: result.bodyBase64 ?? '',
                read: false,
            })
            return {
                id: request.id,
                status: result.status,
                headers: result.headers ?? {},
                setCookies: result.setCookies ?? [],
            }
        },
        async read(id) {
            const held = pending.get(id)
            if (!held || held.read) return { done: true }
            held.read = true
            if (!held.chunk) return { done: true }
            return { done: false, chunk: held.chunk }
        },
        async cancel(id) {
            pending.delete(id)
        },
    }
}

function uploadBody(bytes) {
    let offset = 0
    return {
        length: bytes.byteLength,
        async next() {
            if (offset >= bytes.byteLength) return null
            const chunk = bytes.subarray(offset, offset + 3)
            offset += chunk.byteLength
            return chunk
        },
    }
}

const seen = []
const server = await listen(async (req, res) => {
    const body = await raw(req)
    seen.push({
        method: req.method,
        url: req.url,
        type: req.headers['content-type'],
        length: req.headers['content-length'],
        authorization: req.headers.authorization,
        body,
    })
    if (req.url === '/api/redirect') {
        res.writeHead(302, { location: '/api/landed' })
        res.end()
        return
    }
    if (req.url === '/api/landed') {
        res.writeHead(200, { 'content-type': 'text/plain' })
        res.end('followed')
        return
    }
    if (req.method === 'POST' && req.url === '/api/session') {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end('{"ok":true}')
        return
    }
    if (req.method === 'POST') {
        res.writeHead(201, { 'content-type': 'application/json' })
        res.end('{"id":"file-1"}')
        return
    }
    res.writeHead(200, {
        'content-type': 'application/octet-stream',
        'content-length': String(payload.byteLength),
    })
    res.end(Buffer.from(payload))
})

try {
    const native = nativeFromHelper()
    const attachments = createAppleAttachmentFetch(native)
    const signal = new AbortController().signal
    const posted = await attachments(`${server.origin}/api/upload`, {
        method: 'POST',
        headers: new Headers({
            'Content-Type': 'application/octet-stream',
            Authorization: 'Bearer secret-token',
        }),
        body: uploadBody(payload),
        redirect: 'manual',
        credentials: 'omit',
        signal,
    })
    assert.equal(posted.status, 201)
    assert.equal(await posted.text(), '{"id":"file-1"}')
    assert.equal(seen[0].length, String(payload.byteLength))
    assert.deepEqual(seen[0].body, Buffer.from(payload))
    assert.equal(seen[0].authorization, 'Bearer secret-token')

    const downloaded = await attachments(`${server.origin}/api/file`, {
        method: 'GET',
        headers: new Headers({ Accept: '*/*' }),
        redirect: 'manual',
        credentials: 'omit',
        signal,
    })
    assert.deepEqual(await downloaded.bytes(payload.byteLength, signal), payload)
    await assert.rejects(
        (
            await attachments(`${server.origin}/api/file`, {
                method: 'GET',
                headers: new Headers({ Accept: '*/*' }),
                redirect: 'manual',
                credentials: 'omit',
                signal,
            })
        ).bytes(payload.byteLength - 1, signal),
        /larger than the limit/,
    )

    const redirected = await attachments(`${server.origin}/api/redirect`, {
        method: 'POST',
        headers: new Headers({ 'Content-Type': 'application/octet-stream' }),
        body: uploadBody(payload),
        redirect: 'manual',
        credentials: 'omit',
        signal,
    })
    assert.equal(redirected.status, 302)
    assert.equal(
        seen.some((call) => call.url === '/api/landed'),
        false,
    )

    const json = createAppleStreamingFetch(native)
    const session = await json(`${server.origin}/api/session`, {
        method: 'POST',
        headers: new Headers({ 'Content-Type': 'application/json' }),
        body: '{"email":"ada@example.com"}',
        redirect: 'manual',
        credentials: 'omit',
        signal,
    })
    assert.equal(await session.text(), '{"ok":true}')
    const login = seen.find((call) => call.url === '/api/session')
    assert.equal(login.body.toString('utf8'), '{"email":"ada@example.com"}')
    console.log('Apple attachment loopback passed')
} finally {
    await server.close()
}
