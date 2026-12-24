import { createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createExpoPush, isInstallationId, readExpoWake } from '../src/push/index.ts'
import { createSession, memoryStore } from '../src/session.ts'

const password = crypto.randomUUID()
const tokenOne = `ExponentPushToken[${crypto.randomUUID()}]`
const tokenTwo = `ExponentPushToken[${crypto.randomUUID()}]`
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [{ id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
}
const other = {
    userId: 'user-2',
    email: 'bea@example.com',
    displayName: 'Bea',
    spaces: [{ id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'member' }],
}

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

function body(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => {
            const text = Buffer.concat(chunks).toString()
            resolve(text ? JSON.parse(text) : undefined)
        })
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', cookies = [] } = {}) {
    res.writeHead(status, {
        'content-type': type,
        'set-cookie': cookies,
    })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

async function servePush(options = {}) {
    let issued = 0
    const seen = []
    const registrations = new Map()
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname, headers: req.headers, payload })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            const signed = payload.email === other.email ? other : user
            send(res, 200, signed, { cookies: ['Session=signed; Path=/'] })
            return
        }
        if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
            issued += 1
            send(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/expo' && req.method === 'PUT') {
            if (options.unconfigured) {
                send(res, 404, { title: 'This server cannot send notifications yet.' }, { type: 'application/problem+json' })
                return
            }
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            registrations.set(payload.installationId, payload.token)
            send(res, 204, '')
            return
        }
        if (url.pathname.startsWith('/api/push/expo/') && req.method === 'DELETE') {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            registrations.delete(decodeURIComponent(url.pathname.slice('/api/push/expo/'.length)))
            send(res, 204, '')
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, registrations }
}

async function signedIn(server, store = memoryStore()) {
    const session = createSession({ mode: 'device', store })
    session.bind(server.origin)
    await session.signIn(user.email, password)
    return { session, store }
}

function pushFor(session, store, extras = {}) {
    return createExpoPush({
        session,
        store,
        configured: true,
        readToken: async () => tokenOne,
        ...extras,
    })
}

function assertNoSecret(value) {
    const text = typeof value === 'string' ? value : JSON.stringify(value)
    assert.equal(text.includes(tokenOne), false)
    assert.equal(text.includes(tokenTwo), false)
    assert.equal(text.includes('ExponentPushToken'), false)
}

test('launch and restore do not register until the person opts in', async () => {
    const server = await servePush()
    try {
        const { session, store } = await signedIn(server)
        let reads = 0
        const push = pushFor(session, store, {
            readToken: async () => {
                reads += 1
                return tokenOne
            },
        })
        assert.deepEqual(await push.state(), { status: 'off', problem: null })
        assert.deepEqual(await push.sync(), { status: 'off', problem: null })
        assert.equal(reads, 0)
        assert.equal(server.seen.some((item) => item.path === '/api/push/expo'), false)
        const enabled = await push.enable()
        assert.deepEqual(enabled, { status: 'on', problem: null })
        assertNoSecret(enabled)
        const put = server.seen.find((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(put.payload.token, tokenOne)
        assert.equal(isInstallationId(put.payload.installationId), true)
        assert.match(put.headers.authorization, /^Bearer access-/)
        assert.equal(server.registrations.get(put.payload.installationId), tokenOne)
    } finally {
        await server.close()
    }
})

test('an installation id is made without crypto.randomUUID, as on Android', async () => {
    const server = await servePush()
    try {
        const { session, store } = await signedIn(server)
        const saved = Object.getOwnPropertyDescriptor(globalThis, 'crypto')
        Object.defineProperty(globalThis, 'crypto', { value: {}, configurable: true })
        try {
            const push = pushFor(session, store)
            assert.deepEqual(await push.enable(), { status: 'on', problem: null })
        } finally {
            if (saved) Object.defineProperty(globalThis, 'crypto', saved)
        }
        const put = server.seen.find((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(isInstallationId(put.payload.installationId), true)
        assert.notEqual(put.payload.installationId, '00000000-0000-0000-0000-000000000000')
    } finally {
        await server.close()
    }
})

test('unconfigured builds and servers fail closed without reading a token', async () => {
    const server = await servePush({ unconfigured: true })
    try {
        const { session, store } = await signedIn(server)
        let reads = 0
        const closed = createExpoPush({
            session,
            store,
            configured: false,
            readToken: async () => {
                reads += 1
                return tokenOne
            },
        })
        const state = await closed.enable()
        assert.equal(state.status, 'unconfigured')
        assert.equal(reads, 0)
        assert.equal(server.seen.some((item) => item.path.startsWith('/api/push/expo')), false)
        const push = pushFor(session, store)
        await assert.rejects(() => push.enable(), /cannot send notifications|cannot turn notifications on/)
        assert.equal((await push.state()).status, 'off')
        assert.equal(server.registrations.size, 0)
    } finally {
        await server.close()
    }
})

test('consent is per origin and user, and another account starts off', async () => {
    const first = await servePush()
    const second = await servePush()
    try {
        const store = memoryStore()
        const session = createSession({ mode: 'device', store })
        session.bind(first.origin)
        await session.signIn(user.email, password)
        const push = pushFor(session, store)
        await push.enable()
        await push.leave()
        await session.signOut()
        session.bind(first.origin)
        await session.signIn(other.email, password)
        assert.equal((await push.state()).status, 'off')
        assert.equal((await push.sync()).status, 'off')
        session.bind(second.origin)
        await session.signIn(user.email, password)
        assert.equal((await push.state()).status, 'off')
    } finally {
        await first.close()
        await second.close()
    }
})

test('token rotation registers the new token only after consent', async () => {
    const server = await servePush()
    try {
        const { session, store } = await signedIn(server)
        let current = tokenOne
        const push = pushFor(session, store, { readToken: async () => current })
        assert.equal((await push.rotate(tokenTwo)).status, 'off')
        assert.equal(server.seen.some((item) => item.method === 'PUT'), false)
        await push.enable()
        current = tokenTwo
        const rotated = await push.rotate(tokenTwo)
        assert.equal(rotated.status, 'on')
        assertNoSecret(rotated)
        const puts = server.seen.filter((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(puts.length, 2)
        assert.equal(puts[1].payload.token, tokenTwo)
        assert.equal(puts[0].payload.installationId, puts[1].payload.installationId)
        await push.sync()
        assert.equal(server.seen.filter((item) => item.method === 'PUT').length, 2)
    } finally {
        await server.close()
    }
})

test('leave deletes the installation while the session can still authenticate', async () => {
    const server = await servePush()
    try {
        const { session, store } = await signedIn(server)
        const push = pushFor(session, store)
        await push.enable()
        const installationId = [...server.registrations.keys()][0]
        await push.leave()
        const removed = server.seen.find((item) => item.method === 'DELETE')
        assert.equal(removed.path, `/api/push/expo/${installationId}`)
        assert.match(removed.headers.authorization, /^Bearer access-/)
        assert.equal(server.registrations.size, 0)
        await session.signOut()
        assert.equal((await push.state()).status, 'signed-out')
        assert.equal((await push.readWake({ kind: 'wake' })).refreshInbox, false)
    } finally {
        await server.close()
    }
})

test('wake data can only refresh the inbox and never carries a target', async () => {
    const server = await servePush()
    try {
        const { session, store } = await signedIn(server)
        const push = pushFor(session, store)
        const decision = push.readWake({
            kind: 'wake',
            url: 'https://evil.example/phish',
            thread: 'thread-1',
            target: '/spaces/other',
        })
        assert.deepEqual(decision, { refreshInbox: true })
        assert.equal('url' in decision, false)
        assert.deepEqual(push.readWake({ data: { kind: 'wake', url: 'https://evil.example' } }), { refreshInbox: true })
        assert.deepEqual(push.readWake({ kind: 'run.finished', thread: 'thread-1' }), { refreshInbox: false })
        assert.deepEqual(readExpoWake({ kind: 'wake' }, false), { refreshInbox: false })
        assert.deepEqual(readExpoWake('https://evil.example', true), { refreshInbox: false })
    } finally {
        await server.close()
    }
})

test('errors and state never include the push token', async () => {
    const server = await servePush()
    try {
        const { session, store } = await signedIn(server)
        const push = pushFor(session, store, {
            readToken: async () => 'not-a-token-' + tokenOne,
        })
        await assert.rejects(() => push.enable(), (error) => {
            assertNoSecret(error.message)
            return /usable notification token/.test(error.message)
        })
        const failing = pushFor(session, store, {
            readToken: async () => {
                throw new Error(`platform failed for ${tokenOne}`)
            },
        })
        await assert.rejects(() => failing.enable(), (error) => {
            assertNoSecret(error.message)
            assert.match(error.message, /could not be turned on for this device/)
            return true
        })
        const registration = pushFor(session, store, {
            readToken: async () => {
                throw new Error('This device could not register for notifications.')
            },
        })
        await assert.rejects(() => registration.enable(), /could not register for notifications/)
        assertNoSecret(await pushFor(session, store).state())
    } finally {
        await server.close()
    }
})

test('queued consent and pending token reads cannot register a different user or server', async () => {
    for (const phase of ['queued', 'reading']) {
        const requests = []
        const session = {
            origin: 'https://first.example',
            person: user,
            request: async (...args) => requests.push(args),
        }
        const push = pushFor(session, memoryStore(), {
            readToken: async () => {
                if (phase === 'reading') session.origin = 'https://second.example'
                return tokenOne
            },
        })
        const pending = push.enable()
        if (phase === 'queued') session.person = other
        await assert.rejects(pending, /session changed/)
        assert.deepEqual(requests, [])
        assert.equal((await push.state()).status, 'off')
    }
})

test('shared logout and account switch revoke the opted-in installation before replacing credentials', async () => {
    for (const action of ['logout', 'login']) {
        const server = await servePush()
        try {
            const { session, store } = await signedIn(server)
            const push = pushFor(session, store)
            await push.enable()
            const request = createApiTransport({
                mode: 'device', store,
                push: action === 'logout' ? undefined : { configured: true, readToken: async () => tokenOne },
            })
            await request('resume', { address: server.origin })
            assert.equal(server.registrations.size, 1)
            const start = server.seen.length
            await request(action, { address: server.origin, email: other.email, password })
            assert.equal(server.seen[start].method, 'DELETE')
            assert.equal(server.registrations.size, 0)
            assert.equal((await push.state()).status, 'off')
        } finally {
            await server.close()
        }
    }
})

test('an iPhone upgrades consent, resolves only same-space references and forgets proof offline', async () => {
    const store = memoryStore()
    const calls = []
    const session = {
        origin: 'https://example.org', person: user,
        async request(method, path, body, headers) {
            calls.push({ method, path, body, headers })
            if (method === 'DELETE') throw new Error('offline')
            return { status: 200, value: { threadId: 'verified', spaceId: 'space-a' } }
        },
    }
    const options = { session, store, configured: true, readToken: async () => tokenOne }
    await createExpoPush(options).enable()
    const push = createExpoPush({ ...options, createPreviewKey: async () => crypto.randomUUID() })
    await push.sync()
    await push.sync()
    assert.equal(calls.length, 2)
    const proof = calls[1].headers['Push-Preview-Key']
    assert.ok(proof && proof !== calls[1].body.installationId)
    const wake = { kind: 'wake', reference: crypto.randomUUID(), thread: 'spoofed' }
    assert.equal(await push.previewTarget(wake, 'space-a'), 'verified')
    assert.deepEqual(calls.at(-1).headers, { 'Push-Preview-Key': proof, 'Push-Reference': wake.reference })
    assert.equal(await push.previewTarget(wake, 'space-b'), undefined)
    await push.leave()
    assert.equal(await store.get('drover.push.preview'), null)
    assert.equal(await push.previewTarget(wake, 'space-a'), undefined)
})
