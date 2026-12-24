import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import http from 'node:http'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { sandboxLiveScreen } from '../src/sandboxLiveScreen.ts'
import { ScreenAccessProblem } from '../src/screenAccess.ts'
import { memoryStore } from '../src/session.ts'
import {
    assertLiveScreenUrl,
    createBrowserLiveScreenConnect,
    createNativeLiveScreenConnect,
} from '../src/liveScreenSocket.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    bot: '22222222-2222-4222-8222-222222222222',
    user: '11111111-1111-4111-8111-111111111111',
}
const png = Uint8Array.from(
    Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
        'base64',
    ),
)
const scope = { account: 'owner@example.com', space: ids.space }

function session(overrides = {}) {
    return {
        authorize: async () => ({ bearer: null, cookie: null, antiforgery: null, credentials: 'include' }),
        person: { userId: ids.user, email: 'owner@example.com' },
        origin: 'https://drover.example',
        spaceId: ids.space,
        generation: 1,
        mode: 'browser',
        onReset() {
            return () => {}
        },
        ...overrides,
    }
}

function fakeConnect({ ready = true } = {}) {
    const sent = []
    let socket
    const connect = async () => {
        socket = {
            send(data) {
                sent.push(data)
            },
            close() {
                socket.onclose?.()
            },
            onopen: null,
            onmessage: null,
            onerror: null,
            onclose: null,
        }
        setTimeout(() => {
            socket.onopen?.()
            if (ready) socket.onmessage?.({ data: JSON.stringify({ type: 'ready', control: false }) })
        }, 0)
        return socket
    }
    return {
        sent,
        connect,
        open() {
            return socket
        },
        text(message) {
            socket.onmessage({ data: JSON.stringify(message) })
        },
        frame(width = 1024, height = 768, bytes = png) {
            const header = new Uint8Array(5 + bytes.length)
            header[0] = 0x02
            header[1] = (width >> 8) & 0xff
            header[2] = width & 0xff
            header[3] = (height >> 8) & 0xff
            header[4] = height & 0xff
            header.set(bytes, 5)
            socket.onmessage({ data: header.buffer })
        },
    }
}

async function opened(fake, extras = {}) {
    const frames = []
    const closed = []
    const live = await sandboxLiveScreen({
        account: 'owner@example.com',
        space: ids.space,
        bot: ids.bot,
        onFrame: (frame) => frames.push(frame),
        onClose: (problem) => closed.push(problem),
        session: session(),
        connect: fake.connect,
        ...extras,
    })
    return { live, frames, closed }
}

test('sandboxLiveScreen waits for ready, delivers frames, takes exclusive control, and refuses input while watching', async () => {
    const fake = fakeConnect()
    const { live, frames } = await opened(fake)
    fake.frame()
    assert.equal(frames.length, 1)
    assert.equal(frames[0].width, 1024)
    assert.equal(frames[0].height, 768)
    assert.match(frames[0].screenshot, /^data:image\/png;base64,/)
    await assert.rejects(() => live.input({ kind: 'click', x: 2, y: 3 }), ScreenAccessProblem)
    const taking = live.takeControl()
    fake.text({ type: 'control', on: true })
    await taking
    const clicking = live.input({ kind: 'click', x: 2, y: 3 })
    fake.text({ type: 'ok' })
    await clicking
    assert.equal(JSON.parse(fake.sent.at(-1)).kind, 'click')
    live.close()
})

test('sandboxLiveScreen refuses another account and a closed signal', async () => {
    await assert.rejects(
        () =>
            sandboxLiveScreen({
                account: 'other@example.com',
                space: ids.space,
                bot: ids.bot,
                onFrame: () => {},
                onClose: () => {},
                session: session(),
                connect: fakeConnect().connect,
            }),
        /another account/,
    )
    const signal = AbortSignal.abort()
    await assert.rejects(
        () =>
            sandboxLiveScreen({
                account: 'owner@example.com',
                space: ids.space,
                bot: ids.bot,
                onFrame: () => {},
                onClose: () => {},
                session: session(),
                connect: fakeConnect().connect,
                signal,
            }),
        /closed/,
    )
})

test('sandboxLiveScreen closes a handshake that never becomes ready, and ignores a stale ready', async () => {
    const fake = fakeConnect({ ready: false })
    const closed = []
    const opening = sandboxLiveScreen({
        account: 'owner@example.com',
        space: ids.space,
        bot: ids.bot,
        onFrame: () => {},
        onClose: (problem) => closed.push(problem),
        session: session(),
        connect: fake.connect,
        signal: AbortSignal.timeout(20),
    })
    await assert.rejects(opening, /closed|did not open/)
    fake.open()?.onmessage?.({ data: JSON.stringify({ type: 'ready', control: false }) })
    assert.ok(closed.length >= 1)
})

test('sandboxLiveScreen handles denied, expired, and unexpected control, notice, invalid frames, and stale input', async () => {
    const fake = fakeConnect()
    const { live, frames, closed } = await opened(fake)
    fake.frame()
    const denied = live.takeControl()
    fake.text({ type: 'error', text: 'Another person has control of this screen.' })
    await assert.rejects(denied, /Another person has control/)
    const taking = live.takeControl()
    fake.text({ type: 'control', on: true })
    await taking
    await assert.rejects(() => live.input({ kind: 'click', x: 2, y: 3, view: 'stale' }), /Look at the screen again/)
    fake.text({ type: 'control', on: false })
    await assert.rejects(() => live.input({ kind: 'click', x: 2, y: 3 }), /Take control/)
    fake.frame(0, 768)
    assert.equal(closed.at(-1), 'The screen frame could not be read.')
    live.close()

    const next = fakeConnect()
    const openedNotice = await opened(next)
    next.text({ type: 'notice', text: 'The sandbox will pause because nobody has used this screen.' })
    assert.equal(openedNotice.closed.at(-1), 'The sandbox will pause because nobody has used this screen.')
    assert.equal(frames.length, 1)
})

test('sandboxLiveScreen is registered, scoped to the real session, and cleared on reset', async () => {
    assert.equal(implementedActions.includes('sandboxLiveScreen'), true)
    const fake = fakeConnect()
    const request = createApiTransport({
        mode: 'browser',
        liveScreenConnect: fake.connect,
        readAntiforgery: () => 'token',
        async fetch(url) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: ids.user,
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'owner' },
                    ],
                })
            }
            if (path === '/api/sign-out') return new Response(null, { status: 204 })
            throw new Error(`unexpected ${path}`)
        },
    })
    await request('login', { address: 'https://drover.example', email: 'owner@example.com', password: 'example-password' })
    await assert.rejects(
        request('sandboxLiveScreen', {
            account: 'other@example.com',
            space: ids.space,
            bot: ids.bot,
            onFrame() {},
            onClose() {},
        }),
        /another account/,
    )
    const frames = []
    const closed = []
    const live = await request('sandboxLiveScreen', {
        ...scope,
        bot: ids.bot,
        onFrame: (frame) => frames.push(frame),
        onClose: (problem) => closed.push(problem),
    })
    fake.frame()
    assert.equal(frames.length, 1)
    await request('logout')
    assert.equal(closed.length, 1)
    live.close()
})

test('browser live-screen sockets use arraybuffer, same-origin cookies, and refuse credential headers', async () => {
    const constructed = []
    class FakeSocket {
        binaryType = 'blob'
        onopen = null
        onmessage = null
        onerror = null
        onclose = null
        constructor(url) {
            constructed.push({ url, socket: this })
        }
        send() {}
        close() {}
    }
    const connect = createBrowserLiveScreenConnect('https://drover.example', FakeSocket)
    const url = `wss://drover.example/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/screen/stream`
    const socket = await connect(url, {})
    assert.equal(socket.binaryType, 'arraybuffer')
    assert.equal(constructed[0].url, url)
    await assert.rejects(() => connect(url, { Authorization: 'Bearer secret' }), /signed-in screen socket/)
    await assert.rejects(() => connect(url, { Cookie: 'Session=secret' }), /signed-in screen socket/)
    await assert.rejects(
        () => connect(`wss://other.example/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/screen/stream`, {}),
        /could not be reached/,
    )
    assert.throws(
        () => assertLiveScreenUrl(`wss://drover.example/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/screen/stream?x=1`, 'https://drover.example'),
        /could not be reached/,
    )
})

test('a live screen opens where the URL parser reads HTTP addresses only', (t) => {
    const Whole = globalThis.URL
    t.after(() => { globalThis.URL = Whole })
    // React Native's own class behaves this way on every device.
    globalThis.URL = class extends Whole {
        get origin() { return /^https?:/.test(this.href) ? super.origin : '' }
        get pathname() { return /^https?:/.test(this.href) ? super.pathname : '/' }
        get username() { return /^https?:/.test(this.href) ? super.username : '' }
    }
    const path = `/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/screen/stream`
    assertLiveScreenUrl(`wss://drover.example${path}`, 'https://drover.example')
    assertLiveScreenUrl(`ws://127.0.0.1:8080${path}`, 'http://127.0.0.1:8080')
    for (const url of [`wss://other.example${path}`, `ws://drover.example${path}`, `https://drover.example${path}`,
        `wss://person@drover.example${path}`]) {
        assert.throws(() => assertLiveScreenUrl(url, 'https://drover.example'), /could not be reached/)
    }
})

test('native live-screen sockets send credentials only to the signed-in origin and never send Origin', async () => {
    const seen = []
    const inbox = []
    const native = {
        async open(request) {
            seen.push(request)
            return { id: request.id }
        },
        async send() {},
        async receive() {
            if (inbox.length) return inbox.shift()
            return { done: true }
        },
        async close() {},
    }
    const connect = createNativeLiveScreenConnect(native, 'https://drover.example')
    const url = `wss://drover.example/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/screen/stream`
    const socket = await connect(url, { Authorization: 'Bearer device-token', Origin: undefined })
    assert.equal(seen[0].url, url)
    assert.deepEqual(seen[0].headers, { Authorization: 'Bearer device-token' })
    assert.equal('Origin' in seen[0].headers, false)
    socket.close()
    await assert.rejects(
        () => connect(`wss://evil.example/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/screen/stream`, { Authorization: 'Bearer device-token' }),
        /could not be reached/,
    )
    await assert.rejects(() => connect(url, { Authorization: 'Bearer device-token', Origin: 'https://evil.example' }), /could not be reached/)
})

test('registered sandboxLiveScreen reads a PNG over a loopback WebSocket', async () => {
    const server = await listenScreen()
    try {
        const request = createApiTransport({
            mode: 'browser',
            pageOrigin: server.origin,
            readAntiforgery: () => 'token',
            async fetch(url) {
                const path = new URL(url).pathname
                if (path === '/api/antiforgery') return Response.json({})
                if (path === '/api/sign-in') {
                    return Response.json({
                        userId: ids.user,
                        email: 'owner@example.com',
                        displayName: 'Owner',
                        spaces: [{ id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' }],
                    })
                }
                throw new Error(`unexpected ${path}`)
            },
        })
        await request('login', { address: server.origin, email: 'owner@example.com', password: 'example-password' })
        const frames = []
        const live = await request('sandboxLiveScreen', {
            ...scope,
            bot: ids.bot,
            onFrame: (frame) => frames.push(frame),
            onClose() {},
        })
        await waitFor(() => frames.length === 1)
        assert.equal(frames[0].width, 1)
        assert.equal(frames[0].height, 1)
        assert.match(frames[0].screenshot, /^data:image\/png;base64,/)
        const taking = live.takeControl()
        await waitFor(() => server.messages.some((item) => item.type === 'control' && item.on === true))
        await taking
        live.close()
        assert.equal(server.upgrades, 1)
    } finally {
        await server.close()
    }
})

test('device registered action uses native headers from the real session', async () => {
    const seen = []
    const inbox = [{ text: JSON.stringify({ type: 'ready', control: false }) }]
    const native = {
        async open(request) {
            seen.push(request)
            return { id: request.id }
        },
        async send(request) {
            if (request.text) inbox.push({ text: JSON.stringify({ type: 'control', on: JSON.parse(request.text).on === true }) })
        },
        async receive() {
            while (inbox.length === 0) await new Promise((resolve) => setTimeout(resolve, 5))
            return inbox.shift()
        },
        async close() {
            inbox.push({ done: true })
        },
    }
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        liveScreenSocket: native,
        async fetch(url) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') {
                return new Response(null, { status: 204, headers: { 'set-cookie': 'XSRF-TOKEN=token; Path=/' } })
            }
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: ids.user,
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [{ id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' }],
                })
            }
            if (path === '/api/native/session') {
                return Response.json({ accessToken: 'access-live', refreshToken: 'refresh-live', expiresIn: 3600 })
            }
            throw new Error(`unexpected ${path}`)
        },
    })
    await request('login', { address: 'https://drover.example', email: 'owner@example.com', password: 'example-password' })
    const live = await request('sandboxLiveScreen', {
        ...scope,
        bot: ids.bot,
        onFrame() {},
        onClose() {},
    })
    assert.equal(seen[0].headers.Authorization, 'Bearer access-live')
    assert.equal(seen[0].headers.Origin, undefined)
    live.close()
})

async function listenScreen() {
    const messages = []
    const sockets = new Set()
    let upgrades = 0
    const server = http.createServer((_req, res) => {
        res.writeHead(404)
        res.end()
    })
    server.on('upgrade', (request, socket, head) => {
        upgrades += 1
        sockets.add(socket)
        socket.on('close', () => sockets.delete(socket))
        const key = request.headers['sec-websocket-key']
        const accept = createHash('sha1').update(String(key) + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64')
        socket.write(
            'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n' +
                `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
        )
        const sendText = (value) => socket.write(encodeFrame(0x1, Buffer.from(JSON.stringify(value))))
        const sendBinary = (bytes) => socket.write(encodeFrame(0x2, Buffer.from(bytes)))
        sendText({ type: 'ready', control: false })
        const frame = Buffer.alloc(5 + png.length)
        frame[0] = 0x02
        frame[1] = 0
        frame[2] = 1
        frame[3] = 0
        frame[4] = 1
        frame.set(png, 5)
        sendBinary(frame)
        const parser = clientParser((text) => {
            const message = JSON.parse(text)
            messages.push(message)
            if (message.type === 'control') sendText({ type: 'control', on: message.on === true })
            if (message.type === 'input') sendText({ type: 'ok' })
        })
        socket.on('data', (chunk) => parser.push(chunk))
        if (head?.length) parser.push(head)
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        get upgrades() {
            return upgrades
        },
        messages,
        close: () =>
            new Promise((resolve) => {
                for (const socket of sockets) socket.destroy()
                sockets.clear()
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function encodeFrame(opcode, payload) {
    const length = payload.length
    let header
    if (length < 126) {
        header = Buffer.alloc(2)
        header[0] = 0x80 | opcode
        header[1] = length
    } else {
        header = Buffer.alloc(4)
        header[0] = 0x80 | opcode
        header[1] = 126
        header.writeUInt16BE(length, 2)
    }
    return Buffer.concat([header, payload])
}

function clientParser(onText) {
    let buffer = Buffer.alloc(0)
    return {
        push(chunk) {
            buffer = Buffer.concat([buffer, chunk])
            while (buffer.length >= 2) {
                const opcode = buffer[0] & 0x0f
                const masked = (buffer[1] & 0x80) !== 0
                let length = buffer[1] & 0x7f
                let offset = 2
                if (length === 126) {
                    if (buffer.length < 4) return
                    length = buffer.readUInt16BE(2)
                    offset = 4
                }
                const maskOffset = offset
                if (masked) offset += 4
                if (buffer.length < offset + length) return
                const payload = Buffer.alloc(length)
                buffer.copy(payload, 0, offset, offset + length)
                if (masked) {
                    for (let i = 0; i < length; i += 1) payload[i] ^= buffer[maskOffset + (i & 3)]
                }
                buffer = buffer.subarray(offset + length)
                if (opcode === 0x1) onText(payload.toString('utf8'))
            }
        },
    }
}

async function waitFor(check) {
    const start = Date.now()
    while (!check()) {
        if (Date.now() - start > 2000) throw new Error('timed out')
        await new Promise((resolve) => setTimeout(resolve, 10))
    }
}
