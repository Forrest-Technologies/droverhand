import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import http from 'node:http'
import test from 'node:test'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createSandboxTerminals } from '../src/sandboxTerminalTransport.ts'
import { memoryStore } from '../src/session.ts'

const password = 'correct-horse-battery'
const user = {
    userId: '11111111-1111-4111-8111-111111111111',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [{ id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
}
const member = {
    ...user,
    userId: '22222222-2222-4222-8222-222222222222',
    email: 'bea@example.com',
    displayName: 'Bea',
    spaces: [{ ...user.spaces[0], role: 'member' }],
}
const space = user.spaces[0].id
const bot = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
const otherSpace = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'

test('sandboxTerminal is registered on the scoped dispatcher', () => {
    assert.equal(implementedActions.includes('sandboxTerminal'), true)
    assert.equal(new Set(implementedActions).size, implementedActions.length)
})

test('registered sandboxTerminal uses the signed-in session and a real loopback socket', async () => {
    const rig = await serveTerminal()
    try {
        const request = await signedIn(rig, { mode: 'device' })
        const data = []
        const closed = []
        const session = await request('sandboxTerminal', {
            account: user.email,
            space,
            bot,
            onData: text => data.push(text),
            onClose: problem => closed.push(problem),
            signal: new AbortController().signal,
            origin: 'https://evil.example',
            bearer: 'caller-token',
            request: async () => {
                throw new Error('caller request')
            },
            connect: async () => {
                throw new Error('caller connect')
            },
        })
        await waitFor(() => data.includes('hello'))
        session.write('pwd\n')
        session.resize(100, 40)
        await waitFor(() => rig.writes.includes('pwd\n') && rig.resizes.some(item => item.columns === 100 && item.rows === 40))
        session.close()
        await waitFor(() => closed.length === 1)
        assert.equal(rig.opened.length, 1)
        assert.equal(rig.sockets[0].url.includes('caller-token'), false)
        assert.equal(rig.sockets[0].url.includes('evil.example'), false)
        assert.match(rig.sockets[0].authorization ?? '', /^Bearer access-/)
        assert.equal(rig.sockets[0].origin, undefined)
        assert.equal(rig.commands, 0)
        assert.deepEqual(closed, [undefined])
    } finally {
        await rig.close()
    }
})

test('browser sandboxTerminal sets binaryType and waits for the ready handshake', async () => {
    const rig = await serveTerminal({ replay: 'ok' })
    try {
        const request = await signedIn(rig, { mode: 'browser' })
        const data = []
        const session = await request('sandboxTerminal', {
            account: user.email,
            space,
            bot,
            onData: text => data.push(text),
            onClose: () => {},
            signal: new AbortController().signal,
        })
        await waitFor(() => data.join('') === 'ok').catch(error => {
            throw new Error(`${error.message}: ${JSON.stringify(data)}`)
        })
        session.close()
        assert.equal(rig.sockets[0].authorization, undefined)
        assert.equal(rig.sockets[0].cookie?.includes('Session=signed'), true)
    } finally {
        restoreBrowserSocket()
        await rig.close()
    }
})

test('reconnect reattaches only to the terminal this client opened', async () => {
    const rig = await serveTerminal()
    try {
        const request = await signedIn(rig, { mode: 'device' })
        const first = await openTerminal(request)
        first.session.close()
        rig.listed.push({ terminalId: 'other-operator', startedAt: '2026-12-21T01:00:00Z' })
        const second = await openTerminal(request)
        assert.equal(rig.opened.length, 1)
        assert.equal(rig.attached.at(-1), rig.opened[0])
        assert.notEqual(rig.attached.at(-1), 'other-operator')
        second.session.close()
        rig.listed = rig.listed.filter(row => row.terminalId !== rig.opened[0])
        const third = await openTerminal(request)
        assert.equal(rig.opened.length, 2)
        assert.equal(rig.attached.at(-1), rig.opened[1])
        third.session.close()
    } finally {
        await rig.close()
    }
})

test('unsupported capability, member refusal, stale space and abort fail closed', async () => {
    const unsupported = await serveTerminal({ terminal: false })
    try {
        const request = await signedIn(unsupported, { mode: 'device' })
        const closed = []
        await assert.rejects(
            request('sandboxTerminal', {
                account: user.email, space, bot,
                onData: () => {}, onClose: problem => closed.push(problem),
                signal: new AbortController().signal,
            }),
            /no terminals/,
        )
        assert.deepEqual(closed, ["This server's sandbox provider has no terminals."])
        assert.equal(unsupported.opened.length, 0)
        assert.equal(unsupported.commands, 0)
    } finally {
        await unsupported.close()
    }

    const denied = await serveTerminal({ account: member })
    try {
        const request = await signedIn(denied, { mode: 'device', account: member })
        await assert.rejects(
            request('sandboxTerminal', {
                account: member.email, space, bot,
                onData: () => {}, onClose: () => {},
                signal: new AbortController().signal,
            }),
            /owners and admins/,
        )
        assert.equal(denied.opened.length, 0)
    } finally {
        await denied.close()
    }

    const rig = await serveTerminal()
    try {
        const request = await signedIn(rig, { mode: 'device' })
        await assert.rejects(
            request('sandboxTerminal', {
                account: user.email, space: otherSpace, bot,
                onData: () => {}, onClose: () => {},
                signal: new AbortController().signal,
            }),
            /another space|not here|Choose a space/,
        )
        const aborted = new AbortController()
        aborted.abort()
        await assert.rejects(
            request('sandboxTerminal', {
                account: user.email, space, bot,
                onData: () => {}, onClose: () => {},
                signal: aborted.signal,
            }),
            error => error.name === 'AbortError',
        )
        const unsigned = createApiTransport({ mode: 'device', store: memoryStore(), terminalNative: loopbackNative() })
        await assert.rejects(
            unsigned('sandboxTerminal', {
                account: user.email, space, bot,
                onData: () => {}, onClose: () => {},
                signal: new AbortController().signal,
            }),
            /Sign in|another space|Choose/,
        )
    } finally {
        await rig.close()
    }
})

test('split UTF-8 is delivered incrementally and input is not replayed after close', async () => {
    const rig = await serveTerminal({ splitUtf8: true })
    try {
        const request = await signedIn(rig, { mode: 'device' })
        const data = []
        const session = await request('sandboxTerminal', {
            account: user.email, space, bot,
            onData: text => data.push(text),
            onClose: () => {},
            signal: new AbortController().signal,
        })
        await waitFor(() => data.join('') === '€')
        session.write('once\n')
        await waitFor(() => rig.writes.includes('once\n'))
        session.close()
        const again = await openTerminal(request)
        await delay(30)
        assert.deepEqual(rig.writes, ['once\n'])
        again.session.close()
    } finally {
        await rig.close()
    }
})

test('HTTP redirects and a missing ready handshake never open a shell', async () => {
    const redirected = await serveTerminal({ redirect: true })
    try {
        const request = await signedIn(redirected, { mode: 'device' })
        await assert.rejects(openTerminal(request), /redirected/)
        assert.equal(redirected.opened.length, 0)
    } finally {
        await redirected.close()
    }

    const silent = await serveTerminal({ ready: false })
    try {
        const request = await signedIn(silent, { mode: 'device', timeoutMs: 200 })
        await assert.rejects(openTerminal(request), /did not open/)
        assert.equal(silent.writes.length, 0)
    } finally {
        await silent.close()
    }
})

test('session reset closes the live terminal', async () => {
    const rig = await serveTerminal()
    try {
        const request = await signedIn(rig, { mode: 'device' })
        const closed = []
        await request('sandboxTerminal', {
            account: user.email, space, bot,
            onData: () => {},
            onClose: problem => closed.push(problem),
            signal: new AbortController().signal,
        })
        await request('logout', { account: user.email, space })
        await waitFor(() => closed.length === 1)
    } finally {
        await rig.close()
    }
})

async function openTerminal(request) {
    const data = []
    const closed = []
    const session = await request('sandboxTerminal', {
        account: user.email, space, bot,
        onData: text => data.push(text),
        onClose: problem => closed.push(problem),
        signal: new AbortController().signal,
    })
    return { session, data, closed }
}

async function signedIn(rig, { mode, account = user, timeoutMs } = {}) {
    const cookies = new Map()
    const fetchImpl = async (url, init) => {
        const headers = new Headers(init.headers)
        if (mode === 'browser' && cookies.size) {
            headers.set('cookie', [...cookies].map(([name, value]) => `${name}=${value}`).join('; '))
        }
        const response = await fetch(url, { ...init, headers, redirect: 'manual' })
        for (const cookie of response.headers.getSetCookie?.() ?? []) {
            const pair = cookie.split(';', 1)[0]
            const eq = pair.indexOf('=')
            if (eq > 0) cookies.set(pair.slice(0, eq), pair.slice(eq + 1))
        }
        return response
    }
    const request = createApiTransport({
        mode,
        store: mode === 'device' ? memoryStore() : undefined,
        pageOrigin: mode === 'browser' ? rig.origin : undefined,
        fetch: fetchImpl,
        timeoutMs,
        terminalNative: mode === 'device' ? loopbackNative(rig) : null,
        readAntiforgery: mode === 'browser' ? () => cookies.get('XSRF-TOKEN') ?? null : undefined,
    })
    await request('login', { address: rig.origin, email: account.email, password })
    if (mode === 'browser') bindBrowserCookies(cookies)
    return request
}

const OriginalWebSocket = globalThis.WebSocket

function bindBrowserCookies(cookies) {
    globalThis.WebSocket = class extends OriginalWebSocket {
        constructor(url, protocols) {
            const headers = {}
            if (cookies.size) headers.cookie = [...cookies].map(([name, value]) => `${name}=${value}`).join('; ')
            super(url, protocols ?? { headers })
            this.binaryType = 'arraybuffer'
        }
    }
}

function restoreBrowserSocket() {
    globalThis.WebSocket = OriginalWebSocket
}

function loopbackNative(rig) {
    const sockets = new Map()
    return {
        async open({ id, url, headers }) {
            const socket = new WebSocket(url, { headers })
            socket.binaryType = 'arraybuffer'
            const inbox = []
            let wake
            const pending = {
                socket,
                inbox,
                closed: false,
                wait: () => new Promise(resolve => { wake = resolve }),
                push(item) {
                    inbox.push(item)
                    wake?.()
                    wake = undefined
                },
            }
            socket.addEventListener('message', event => {
                if (typeof event.data === 'string') pending.push({ text: event.data })
                else pending.push({ data: Buffer.from(event.data).toString('base64') })
            })
            socket.addEventListener('close', () => {
                pending.closed = true
                pending.push({ done: true })
            })
            await new Promise((resolve, reject) => {
                socket.addEventListener('open', resolve, { once: true })
                socket.addEventListener('error', () => reject(new Error('native open failed')), { once: true })
            })
            sockets.set(id, pending)
            return { id }
        },
        async send({ id, text, data }) {
            const pending = sockets.get(id)
            if (!pending) throw new Error('missing socket')
            if (typeof text === 'string') pending.socket.send(text)
            else pending.socket.send(Buffer.from(data, 'base64'))
        },
        async receive(id) {
            const pending = sockets.get(id)
            if (!pending) return { done: true }
            while (pending.inbox.length === 0 && !pending.closed) await pending.wait()
            return pending.inbox.shift() ?? { done: true }
        },
        async close(id) {
            const pending = sockets.get(id)
            pending?.socket.close()
            sockets.delete(id)
        },
    }
}

async function serveTerminal({
    terminal = true,
    account = user,
    replay = 'hello',
    ready = true,
    redirect = false,
    splitUtf8 = false,
} = {}) {
    const opened = []
    const attached = []
    const writes = []
    const resizes = []
    const sockets = []
    let listed = []
    let commands = 0
    let issued = 0
    const upgraded = new Set()
    const server = http.createServer(async (req, res) => {
        const url = new URL(req.url ?? '/', 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, payload?.email === member.email ? member : account, {
                cookies: ['Session=signed; Path=/', 'XSRF-TOKEN=anti; Path=/'],
            })
            return
        }
        if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
            issued += 1
            send(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            send(res, 200, account)
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '')
            return
        }
        if (!authorized(req)) {
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        const sandbox = `/api/spaces/${space}/bots/${bot}/sandbox`
        if (redirect && url.pathname === sandbox) {
            res.writeHead(302, { location: 'https://evil.example/steal' })
            res.end()
            return
        }
        if (url.pathname === sandbox && req.method === 'GET') {
            if (account.spaces[0].role === 'member') {
                send(res, 403, { title: 'Forbidden' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, { terminal, available: true, hasSandbox: true, state: 'running' })
            return
        }
        if (url.pathname === `${sandbox}/commands`) {
            commands += 1
            send(res, 200, { stdout: 'nope' })
            return
        }
        if (url.pathname === `${sandbox}/terminals` && req.method === 'GET') {
            send(res, 200, listed)
            return
        }
        if (url.pathname === `${sandbox}/terminals` && req.method === 'POST') {
            const terminalId = `term-${opened.length + 1}`
            opened.push(terminalId)
            listed = [...listed, { terminalId, startedAt: '2026-12-21T00:00:00Z' }]
            send(res, 201, { terminalId })
            return
        }
        send(res, 404, { title: 'Not Found' }, { type: 'application/problem+json' })
    })
    server.on('upgrade', (req, socket) => {
        const url = new URL(req.url ?? '/', 'http://127.0.0.1')
        const match = url.pathname.match(new RegExp(`^/api/spaces/${space}/bots/${bot}/sandbox/terminals/([^/]+)/stream$`))
        sockets.push({
            url: req.url,
            authorization: req.headers.authorization,
            cookie: req.headers.cookie,
            origin: req.headers.origin,
        })
        if (!match || !authorized(req)) {
            socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
            socket.destroy()
            return
        }
        attached.push(decodeURIComponent(match[1]))
        upgraded.add(socket)
        socket.on('close', () => upgraded.delete(socket))
        accept(req, socket)
        const client = wrap(socket)
        if (ready) client.sendText(JSON.stringify({ type: 'ready', replayedBytes: replay.length }))
        if (splitUtf8) {
            const euro = Buffer.from('€', 'utf8')
            client.sendBinary(euro.subarray(0, 1))
            client.sendBinary(euro.subarray(1))
        } else if (replay) {
            client.sendBinary(Buffer.from(replay, 'utf8'))
        }
        client.on('text', text => {
            const payload = JSON.parse(text)
            if (payload.type === 'resize') resizes.push(payload)
        })
        client.on('binary', data => writes.push(data.toString('utf8')))
    })
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        opened,
        attached,
        writes,
        resizes,
        sockets,
        get listed() { return listed },
        set listed(value) { listed = value },
        get commands() { return commands },
        close: () => new Promise(resolve => {
            for (const socket of upgraded) socket.destroy()
            upgraded.clear()
            server.closeAllConnections()
            server.close(() => resolve())
        }),
    }
}

function authorized(req) {
    return Boolean(req.headers.authorization?.startsWith('Bearer access-') || req.headers.cookie?.includes('Session=signed'))
}

function body(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', chunk => chunks.push(chunk))
        req.on('end', () => {
            const text = Buffer.concat(chunks).toString()
            resolve(text ? JSON.parse(text) : undefined)
        })
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', cookies = [] } = {}) {
    res.writeHead(status, { 'content-type': type, 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

function accept(req, socket) {
    const key = req.headers['sec-websocket-key']
    const acceptKey = createHash('sha1').update(`${key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`).digest('base64')
    socket.write(
        'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' +
            acceptKey +
            '\r\n\r\n',
    )
}

function wrap(socket) {
    const listeners = { text: [], binary: [], binaryType: [] }
    let buffer = Buffer.alloc(0)
    socket.on('data', chunk => {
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
            } else if (length === 127) {
                if (buffer.length < 10) return
                length = Number(buffer.readBigUInt64BE(2))
                offset = 10
            }
            const mask = masked ? 4 : 0
            if (buffer.length < offset + mask + length) return
            let payload = buffer.subarray(offset + mask, offset + mask + length)
            if (masked) {
                const key = buffer.subarray(offset, offset + 4)
                payload = Buffer.from(payload.map((byte, index) => byte ^ key[index % 4]))
            }
            buffer = buffer.subarray(offset + mask + length)
            if (opcode === 1) for (const listener of listeners.text) listener(payload.toString('utf8'))
            if (opcode === 2) for (const listener of listeners.binary) listener(payload)
            if (opcode === 8) socket.end()
        }
    })
    return {
        on(name, listener) { listeners[name].push(listener) },
        sendText(text) { socket.write(frame(1, Buffer.from(text))) },
        sendBinary(data) { socket.write(frame(2, data)) },
    }
}

function frame(opcode, payload) {
    const header = payload.length < 126
        ? Buffer.from([0x80 | opcode, payload.length])
        : Buffer.concat([Buffer.from([0x80 | opcode, 126]), (() => { const out = Buffer.alloc(2); out.writeUInt16BE(payload.length); return out })()])
    return Buffer.concat([header, payload])
}

function waitFor(check, ms = 2000) {
    const start = Date.now()
    return new Promise((resolve, reject) => {
        const tick = () => {
            if (check()) return resolve()
            if (Date.now() - start > ms) return reject(new Error('timed out'))
            setTimeout(tick, 10)
        }
        tick()
    })
}

function delay(ms) {
    return new Promise(resolve => setTimeout(resolve, ms))
}

test('a queued terminal cannot follow a change of space', async () => {
    const calls = []
    const session = {
        person: user, origin: 'https://example.test', spaceId: space, generation: 1,
        async request(method, path) {
            calls.push(path)
            return { status: 403 }
        },
    }
    const terminals = createSandboxTerminals({ session })
    const pending = terminals.open({ bot, onData() {}, onClose() {}, signal: new AbortController().signal })
    session.spaceId = otherSpace
    session.generation++
    await assert.rejects(pending, /session changed/)
    assert.deepEqual(calls, [])
})
