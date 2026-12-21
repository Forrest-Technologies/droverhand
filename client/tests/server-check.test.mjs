import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import net from 'node:net'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createBrowserEntryTransport } from '../src/browserLiveEntry.ts'
import { memoryStore } from '../src/session.ts'
import { readServerAddress } from '../src/serverAddress.ts'

const secret = 'sam:secret-password'

function recordingStore() {
    const store = memoryStore()
    const written = []
    return {
        ...store,
        written,
        set: async (key, value) => {
            written.push([key, value])
            await store.set(key, value)
        },
    }
}

async function listen(handler) {
    const seen = []
    const server = http.createServer(async (req, res) => {
        const path = new URL(req.url, 'http://127.0.0.1').pathname
        seen.push({
            method: req.method,
            path,
            headers: req.headers,
            url: req.url,
        })
        await handler(req, res, path)
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    return {
        origin: `http://127.0.0.1:${server.address().port}`,
        port: server.address().port,
        seen,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function json(res, status, value, headers = {}) {
    res.writeHead(status, { 'content-type': 'application/json', ...headers })
    res.end(value === undefined ? '' : JSON.stringify(value))
}

async function droverServer({ setup = 'open', registration = 'closed', session = 401 } = {}) {
    return listen((req, res, path) => {
        if (path === '/api/setup' && req.method === 'GET') {
            if (setup === 'open') return json(res, 200, { requiresCode: true }, { 'set-cookie': 'probe=1; Path=/' })
            res.writeHead(404)
            return res.end()
        }
        if (path === '/api/register' && req.method === 'GET') {
            if (registration === 'open') return json(res, 200, { termsVersion: null })
            res.writeHead(404)
            return res.end()
        }
        if (path === '/api/session' && req.method === 'GET') {
            if (session === 401) {
                res.writeHead(401, { 'content-type': 'application/problem+json' })
                return res.end(JSON.stringify({ status: 401, title: 'Unauthorized' }))
            }
            res.writeHead(session)
            return res.end()
        }
        res.writeHead(404)
        res.end()
    })
}

function assertSafe(error, forbidden = []) {
    const text = `${error.message}\n${error.stack ?? ''}`
    for (const value of [secret, 'secret-password', 'sam:', ...forbidden]) {
        assert.equal(text.includes(value), false, value)
    }
    assert.equal(/unsupported version|too old|update droverhand/i.test(error.message), false)
}

test('checkServer is registered', () => {
    assert.equal(implementedActions.includes('checkServer'), true)
    assert.equal(new Set(implementedActions).size, implementedActions.length)
})

test('human server addresses normalize to a canonical origin and drop userinfo', () => {
    const rows = [
        ['drover.example.org', 'https://drover.example.org'],
        [' https://drover.example.org/ ', 'https://drover.example.org'],
        ['https://drover.example.org/sign-in?x=1', 'https://drover.example.org'],
        ['https://sam:secret-password@drover.example.org', 'https://drover.example.org'],
        ['user:pass@drover.example.org', 'https://drover.example.org'],
        ['192.168.1.20:8443', 'https://192.168.1.20:8443'],
        ['http://drover.example.org', 'https://drover.example.org'],
        ['http://192.168.1.20:8080', 'https://192.168.1.20:8080'],
        ['http://localhost:8080', 'http://localhost:8080'],
        ['http://127.0.0.1:8080', 'http://127.0.0.1:8080'],
        ['http://[::1]:8080', 'http://[::1]:8080'],
        ['localhost:8080', 'https://localhost:8080'],
    ]
    for (const [typed, origin] of rows) {
        const read = readServerAddress(typed)
        assert.equal(read.origin, origin, typed)
        assert.equal(JSON.stringify(read).includes('secret'), false, typed)
        assert.equal(JSON.stringify(read).includes('user:pass'), false, typed)
    }
    assert.equal(readServerAddress('http://drover.example.org').typedHttp, true)
    assert.throws(() => readServerAddress(''), /Enter the address of your DroverHand server/)
    assert.throws(() => readServerAddress('not a host'), /not a server address/)
    assert.throws(() => readServerAddress('ftp://drover.example.org'), /not a server address/)
})

test('checkServer returns the canonical origin for an open DroverHand server and remembers nothing', async () => {
    const server = await droverServer()
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store })
    try {
        const typed = ` ${server.origin}/sign-in?x=1 `
        assert.deepEqual(await request('checkServer', { address: typed }), { address: server.origin })
        assert.equal(await request('address'), null)
        assert.deepEqual(store.written, [])
        assert.equal(server.seen.length, 1)
        assert.equal(server.seen[0].path, '/api/setup')
        assert.equal(server.seen[0].headers.cookie, undefined)
        assert.equal(server.seen[0].headers.authorization, undefined)
        assert.equal(server.seen[0].headers['x-xsrf-token'], undefined)
    } finally {
        await server.close()
    }
})

test('a closed DroverHand server is recognized without claiming an unsupported version', async () => {
    const closed = await droverServer({ setup: 'closed', registration: 'closed', session: 401 })
    const registered = await droverServer({ setup: 'closed', registration: 'open' })
    const request = createApiTransport({ mode: 'device', store: memoryStore() })
    try {
        assert.deepEqual(await request('checkServer', { address: closed.origin }), { address: closed.origin })
        assert.deepEqual(
            closed.seen.map((call) => call.path),
            ['/api/setup', '/api/register', '/api/session'],
        )
        assert.deepEqual(await request('checkServer', { address: registered.origin }), { address: registered.origin })
        assert.deepEqual(
            registered.seen.map((call) => call.path),
            ['/api/setup', '/api/register'],
        )
        assert.equal(await request('address'), null)
    } finally {
        await closed.close()
        await registered.close()
    }
})

test('userinfo never reaches a request, setting, error, or log text', async () => {
    const server = await droverServer()
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store })
    const address = server.origin.replace('http://', `http://${secret}@`)
    try {
        const result = await request('checkServer', { address })
        assert.deepEqual(result, { address: server.origin })
        const seen = JSON.stringify(server.seen)
        assert.equal(seen.includes('secret-password'), false)
        assert.equal(seen.includes('sam'), false)
        assert.deepEqual(store.written, [])
        assert.equal(JSON.stringify(result).includes('secret'), false)
    } finally {
        await server.close()
    }
})

test('plain HTTP to another machine is rewritten to HTTPS and never sent', async () => {
    const seen = []
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async (url, init) => {
            seen.push({ url, credentials: init.credentials, cookie: init.headers.get('cookie'), authorization: init.headers.get('authorization') })
            throw Object.assign(new TypeError('fetch failed'), { cause: { code: 'ECONNREFUSED', message: 'connect ECONNREFUSED' } })
        },
    })
    await assert.rejects(
        request('checkServer', { address: 'http://drover.example.org' }),
        (error) => {
            assert.match(error.message, /did not answer over HTTPS/)
            assert.match(error.message, /only over HTTPS/)
            assertSafe(error)
            return true
        },
    )
    assert.equal(seen.length > 0, true)
    assert.equal(seen.every((call) => call.url.startsWith('https://drover.example.org/api/')), true)
    assert.equal(seen.every((call) => call.credentials === 'omit' && call.cookie === null && call.authorization === null), true)
})

test('omitted loopback scheme tries HTTPS, then the local HTTP server', async () => {
    const server = await droverServer()
    const request = createApiTransport({ mode: 'device', store: memoryStore(), timeoutMs: 400 })
    try {
        const typed = `127.0.0.1:${server.port}`
        assert.deepEqual(await request('checkServer', { address: typed }), { address: server.origin })
        assert.equal(server.seen[0].path, '/api/setup')
        assert.equal(await request('address'), null)
    } finally {
        await server.close()
    }
})

test('a host that answers with another contract is not called DroverHand, and version is not guessed', async () => {
    const other = await listen((req, res) => {
        json(res, 200, { hello: 'world' })
    })
    const missing = await listen((req, res) => {
        res.writeHead(404, { 'content-type': 'text/plain' })
        res.end('no')
    })
    const request = createApiTransport({ mode: 'device', store: memoryStore() })
    try {
        await assert.rejects(request('checkServer', { address: other.origin }), (error) => {
            assert.match(error.message, /not as a DroverHand server/)
            assertSafe(error)
            return true
        })
        await assert.rejects(request('checkServer', { address: missing.origin }), (error) => {
            assert.match(error.message, /not as a DroverHand server/)
            assertSafe(error)
            return true
        })
        assert.equal(await request('address'), null)
    } finally {
        await other.close()
        await missing.close()
    }
})

test('redirects are refused and not followed', async () => {
    const server = await listen((req, res) => {
        res.writeHead(302, { location: 'https://evil.example/api/setup' })
        res.end()
    })
    const request = createApiTransport({ mode: 'device', store: memoryStore() })
    try {
        await assert.rejects(request('checkServer', { address: server.origin }), /redirected/)
        assert.equal(server.seen.length, 1)
        assert.equal(await request('address'), null)
    } finally {
        await server.close()
    }
})

test('certificate, name, refused, and timeout failures stay distinct', async () => {
    const requestFor = (cause) =>
        createApiTransport({
            mode: 'device',
            store: memoryStore(),
            fetch: async () => {
                throw Object.assign(new TypeError('fetch failed'), { cause })
            },
        })
    await assert.rejects(
        requestFor({ code: 'DEPTH_ZERO_SELF_SIGNED_CERT', message: 'self signed certificate' })('checkServer', {
            address: 'https://drover.example.org',
        }),
        /does not trust the certificate of drover.example.org/,
    )
    await assert.rejects(
        requestFor({ code: 'ENOTFOUND', message: 'getaddrinfo ENOTFOUND drover.example.org' })('checkServer', {
            address: 'drover.example.org',
        }),
        /No server was found at drover.example.org/,
    )

    const closed = net.createServer()
    await new Promise((resolve) => closed.listen(0, '127.0.0.1', resolve))
    const port = closed.address().port
    await new Promise((resolve) => closed.close(resolve))
    const live = createApiTransport({ mode: 'device', store: memoryStore(), timeoutMs: 400 })
    await assert.rejects(live('checkServer', { address: `http://127.0.0.1:${port}` }), /did not accept the connection/)

    const hanging = await listen(() => {})
    try {
        const timed = createApiTransport({ mode: 'device', store: memoryStore(), timeoutMs: 50 })
        await assert.rejects(timed('checkServer', { address: hanging.origin }), /did not answer within 15 seconds/)
    } finally {
        await hanging.close()
    }
})

test('empty and malformed addresses never reach the network', async () => {
    let sent = 0
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async () => {
            sent += 1
            throw new TypeError('not expected')
        },
    })
    await assert.rejects(request('checkServer', {}), /Enter the address of your DroverHand server/)
    await assert.rejects(request('checkServer', { address: '   ' }), /Enter the address of your DroverHand server/)
    await assert.rejects(request('checkServer', { address: 'not a host' }), /not a server address/)
    assert.equal(sent, 0)
})

test('the browser stays on the page origin and omits cookies for the check', async () => {
    const server = await droverServer()
    const calls = []
    const browserFetch = async (url, init) => {
        const headers = new Headers(init.headers)
        calls.push({
            url,
            credentials: init.credentials,
            cookie: headers.get('cookie'),
            authorization: headers.get('authorization'),
        })
        return fetch(url, { ...init, headers })
    }
    const request = createBrowserEntryTransport({
        pageOrigin: server.origin,
        fetch: browserFetch,
    })
    try {
        await assert.rejects(request('checkServer', { address: 'https://other.example' }), /stays on this server/)
        assert.equal(calls.length, 0)
        assert.deepEqual(await request('checkServer', { address: `${server.origin}/sign-in` }), { address: server.origin })
        assert.equal(calls.length, 1)
        assert.equal(calls[0].credentials, 'omit')
        assert.equal(calls[0].cookie, null)
        assert.equal(calls[0].authorization, null)
        assert.equal(server.seen[0].headers.cookie, undefined)
        assert.equal(await request('address'), server.origin)
    } finally {
        await server.close()
    }
})

test('a failed check does not bind a later login address', async () => {
    const other = await listen((req, res) => {
        json(res, 200, { nope: true })
    })
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store })
    try {
        await assert.rejects(request('checkServer', { address: other.origin }), /not as a DroverHand server/)
        assert.equal(await request('address'), null)
        assert.deepEqual(store.written, [])
        await assert.rejects(request('login', { address: other.origin, email: 'ada@example.com', password: 'twelve chars+' }), /connect|setup|token|refused|404|DroverHand|answer/i)
    } finally {
        await other.close()
    }
})
