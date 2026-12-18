import test from 'node:test'
import assert from 'node:assert/strict'
import {
    appleAttachmentFetch,
    appleAttachmentMaxBytes,
    createAppleAttachmentFetch,
} from '../src/appleAttachmentFetch.ts'
import { bindAppleHttp, bytesFromBase64, bytesToBase64 } from '../src/appleFetch.ts'

const payload = Uint8Array.from([0x00, 0xff, 0x80, 0xc3, 0x28, 0x0a, 0x7f, 0xfe, 0x01, 0x00])

function uploadBody(bytes, chunk = 3) {
    let offset = 0
    return {
        length: bytes.byteLength,
        async next() {
            if (offset >= bytes.byteLength) return null
            const piece = bytes.subarray(offset, offset + chunk)
            offset += piece.byteLength
            return piece
        },
    }
}

function fakeNative(handler) {
    const reads = new Map()
    return {
        opens: [],
        cancelled: [],
        async open(request) {
            this.opens.push(request)
            const reply = await handler(request)
            reads.set(request.id, { chunks: reply.chunks ?? [], index: 0 })
            return {
                id: request.id,
                status: reply.status,
                headers: reply.headers ?? {},
                setCookies: reply.setCookies ?? [],
            }
        },
        async read(id) {
            const held = reads.get(id)
            if (!held || held.index >= held.chunks.length) return { done: true }
            const chunk = held.chunks[held.index]
            held.index += 1
            return { done: false, chunk }
        },
        async cancel(id) {
            this.cancelled.push(id)
        },
    }
}

test('appleAttachmentFetch fails closed when the streaming adapter is missing', async () => {
    bindAppleHttp(null)
    await assert.rejects(
        () =>
            appleAttachmentFetch('https://example.test/api/file', {
                method: 'GET',
                headers: new Headers(),
                redirect: 'manual',
                credentials: 'omit',
                signal: new AbortController().signal,
            }),
        /Live Apple networking is unavailable/,
    )
    assert.throws(() => createAppleAttachmentFetch(undefined), /Live Apple networking is unavailable/)
    bindAppleHttp(undefined)
})

test('attachment fetch posts exact non-UTF8 bytes and reads a bounded download', async () => {
    const native = fakeNative(async (request) => {
        if (request.method === 'POST') {
            return {
                status: 201,
                headers: { 'Content-Type': 'application/json' },
                chunks: [Buffer.from('{"id":"file-1"}').toString('base64')],
            }
        }
        return {
            status: 200,
            headers: { 'Content-Type': 'application/octet-stream' },
            chunks: [bytesToBase64(payload)],
        }
    })
    const fetch = createAppleAttachmentFetch(native)
    const signal = new AbortController().signal
    const posted = await fetch('https://example.test/api/upload', {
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
    assert.equal(native.opens.length, 1)
    assert.equal(native.opens[0].body, undefined)
    assert.equal(native.opens[0].bodyBase64, bytesToBase64(payload))
    assert.deepEqual(bytesFromBase64(native.opens[0].bodyBase64), payload)
    assert.equal(native.opens[0].headers['Content-Length'] ?? native.opens[0].headers['content-length'], String(payload.byteLength))
    assert.equal(native.opens[0].headers.Authorization ?? native.opens[0].headers.authorization, 'Bearer secret-token')

    const downloaded = await fetch('https://example.test/api/file', {
        method: 'GET',
        headers: new Headers({ Accept: '*/*' }),
        redirect: 'manual',
        credentials: 'omit',
        signal,
    })
    assert.deepEqual(await downloaded.bytes(payload.byteLength, signal), payload)
})

test('attachment fetch keeps JSON bodies as text and refuses an oversized upload', async () => {
    const native = fakeNative(async () => ({
        status: 204,
        headers: {},
        chunks: [],
    }))
    const fetch = createAppleAttachmentFetch(native)
    const signal = new AbortController().signal
    const response = await fetch('https://example.test/api/session', {
        method: 'POST',
        headers: new Headers({ 'Content-Type': 'application/json' }),
        body: '{"grant":"abc"}',
        redirect: 'manual',
        credentials: 'omit',
        signal,
    })
    assert.equal(response.status, 204)
    assert.equal(native.opens[0].body, '{"grant":"abc"}')
    assert.equal(native.opens[0].bodyBase64, undefined)

    await assert.rejects(
        () =>
            fetch('https://example.test/api/upload', {
                method: 'POST',
                headers: new Headers({ 'Content-Type': 'application/octet-stream' }),
                body: {
                    length: appleAttachmentMaxBytes + 1,
                    async next() {
                        return null
                    },
                },
                redirect: 'manual',
                credentials: 'omit',
                signal,
            }),
        /larger than the limit/,
    )
    assert.equal(native.opens.length, 1)
})

test('attachment fetch cancels a blocked download and an aborted upload', async () => {
    let rejectRead
    let readStarted
    const readGate = new Promise((resolve) => {
        readStarted = resolve
    })
    const native = fakeNative(async () => ({
        status: 200,
        headers: { 'Content-Type': 'application/octet-stream' },
        chunks: [],
    }))
    native.read = () => {
        readStarted()
        return new Promise((_, reject) => {
            rejectRead = reject
        })
    }
    native.cancel = async (id) => {
        native.cancelled.push(id)
        rejectRead?.(new Error('The request was cancelled.'))
    }
    const fetch = createAppleAttachmentFetch(native)
    const controller = new AbortController()
    const response = await fetch('https://example.test/api/file', {
        method: 'GET',
        headers: new Headers(),
        redirect: 'manual',
        credentials: 'omit',
        signal: controller.signal,
    })
    const pending = response.bytes(16, controller.signal)
    await readGate
    controller.abort()
    await assert.rejects(pending, (error) => error.name === 'AbortError')
    assert.equal(native.cancelled.length > 0, true)

    const upload = new AbortController()
    upload.abort()
    await assert.rejects(
        () =>
            fetch('https://example.test/api/upload', {
                method: 'POST',
                headers: new Headers(),
                body: uploadBody(payload),
                redirect: 'manual',
                credentials: 'omit',
                signal: upload.signal,
            }),
        (error) => error.name === 'AbortError',
    )
})

test('attachment fetch source does not use browser-only stream constructors', async () => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const source = readFileSync(resolve(import.meta.dirname, '../src/appleAttachmentFetch.ts'), 'utf8')
    assert.doesNotMatch(source, /ReadableStream/)
    assert.doesNotMatch(source, /globalThis\.fetch/)
    assert.doesNotMatch(source, /\bbtoa\b|\batob\b/)
})
