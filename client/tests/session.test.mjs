import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createApiTransport } from '../src/actions.ts'
import { createSession, memoryStore, originKey, refreshKey } from '../src/session.ts'
import { createAttachmentGateway } from '../src/sessionGateway.ts'
import { createSessionCallScope } from '../src/sessionCall.ts'
import { readSessionScope } from '../src/sessionScope.ts'

const password = 'correct-horse-battery'
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: 'space-b', kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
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

function clientFor(store, extras = {}) {
    return createApiTransport({ mode: 'device', store, ...extras })
}

async function serveAuth(account = user) {
    let issued = 0
    const seen = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname, headers: req.headers, payload })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            const signed = payload.email === other.email ? other : account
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
            send(res, 200, payload?.email === other.email ? other : account)
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '')
            return
        }
        if (url.pathname.endsWith('/bots')) {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, [])
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, issued: () => issued }
}

test('cold launch restores the last authenticated origin and resume works after a restart', async () => {
    const server = await serveAuth()
    const store = memoryStore()
    try {
        const first = clientFor(store)
        assert.equal(await first('address'), null)
        await first('login', { address: server.origin, email: user.email, password })
        assert.equal(await store.get(originKey()), server.origin)
        const restarted = clientFor(store)
        assert.equal(await restarted('address'), server.origin)
        const person = await restarted('resume', { address: await restarted('address') })
        assert.equal(person.account, user.email)
        assert.equal(await store.get(refreshKey(server.origin)), 'refresh-2')
        assert.equal(JSON.stringify(person).includes('access-'), false)
        assert.equal(JSON.stringify(person).includes('refresh-'), false)
    } finally {
        await server.close()
    }
})

test('logout forgets the saved origin, and a failed sign-in does not remember one', async () => {
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 400, { title: 'Those details were not accepted.' }, { type: 'application/problem+json' })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = memoryStore()
    try {
        const request = clientFor(store)
        await assert.rejects(request('login', { address: server.origin, email: user.email, password }))
        assert.equal(await store.get(originKey()), null)
        const restarted = clientFor(store)
        assert.equal(await restarted('address'), null)
    } finally {
        await server.close()
    }

    const live = await serveAuth()
    const saved = memoryStore()
    try {
        const request = clientFor(saved)
        await request('login', { address: live.origin, email: user.email, password })
        await request('logout')
        assert.equal(await saved.get(originKey()), null)
        assert.equal(await saved.get(refreshKey(live.origin)), null)
        const restarted = clientFor(saved)
        assert.equal(await restarted('address'), null)
        assert.equal(await restarted('resume', { address: live.origin }), null)
    } finally {
        await live.close()
    }
})

test('logout still clears local credentials when the server cannot be reached', async () => {
    const server = await serveAuth()
    const store = memoryStore()
    try {
        const request = clientFor(store)
        await request('login', { address: server.origin, email: user.email, password })
        await server.close()
        await request('logout')
        assert.equal(await store.get(refreshKey(server.origin)), null)
        assert.equal(await store.get(originKey()), null)
        await assert.rejects(request('bots', { account: user.email, space: 'space-a' }), /Sign in|space|account/)
    } finally {
        await server.close().catch(() => {})
    }
})

test('a browser session stays on the page origin and does not write a device origin', async () => {
    const store = memoryStore()
    const session = createSession({
        mode: 'browser',
        pageOrigin: 'https://app.example',
        store,
        fetch: async () => {
            throw new Error('network')
        },
    })
    assert.equal(await session.address(), 'https://app.example')
    assert.throws(() => session.bind('https://other.example'), /browser stays/)
    assert.equal(session.origin, 'https://app.example')
    assert.equal(await store.get(originKey()), null)
})

test('authorize binds credentials to the captured origin, user, and space', async () => {
    const alpha = await serveAuth()
    const beta = await serveAuth()
    const store = memoryStore()
    const session = createSession({ mode: 'device', store })
    try {
        session.bind(alpha.origin)
        await session.signIn(user.email, password)
        session.useSpace(user.email, 'space-a')
        const scope = readSessionScope(session)
        const auth = await session.authorize(scope, 'GET')
        assert.equal(auth.bearer, 'access-1')
        assert.equal(auth.cookie, null)
        assert.equal(auth.credentials, 'omit')
        session.bind(beta.origin)
        const stale = await session.authorize(scope, 'DELETE')
        assert.equal(stale?.bearer, 'access-2')
        assert.equal(
            beta.seen.some((call) => String(call.headers.authorization ?? '').includes('access-')),
            false,
        )
        session.bind(alpha.origin)
        await session.restore()
        session.useSpace(user.email, 'space-a')
        await session.signOut()
        assert.equal(await session.authorize(scope, 'GET'), null)
    } finally {
        await alpha.close()
        await beta.close()
    }
})

test('authorize returns null when the account changes during the mint', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let entered
    const started = new Promise((resolve) => {
        entered = resolve
    })
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' ? undefined : await body(req)
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, payload.email === other.email ? other : user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 1 })
            return
        }
        if (url.pathname === '/api/native/refresh') {
            entered()
            await held
            send(res, 200, { accessToken: 'access-2', refreshToken: 'refresh-2', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            send(res, 200, user)
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const session = createSession({ mode: 'device', store: memoryStore(), now: () => Date.now() + 60_000 })
    try {
        session.bind(server.origin)
        await session.signIn(user.email, password)
        session.useSpace(user.email, 'space-a')
        const scope = readSessionScope(session)
        const pending = session.authorize(scope, 'GET')
        await started
        await session.signIn(other.email, password)
        release()
        assert.equal(await pending, null)
    } finally {
        release()
        await server.close()
    }
})

test('token rotation stores the new refresh token and never returns it to the caller', async () => {
    const server = await serveAuth()
    const store = memoryStore()
    try {
        const request = clientFor(store)
        await request('login', { address: server.origin, email: user.email, password })
        const restarted = clientFor(store)
        const person = await restarted('resume', { address: server.origin })
        assert.equal(person.account, user.email)
        assert.equal(await store.get(refreshKey(server.origin)), 'refresh-2')
        const refresh = server.seen.find((call) => call.path === '/api/native/refresh')
        assert.equal(refresh.payload.refreshToken, 'refresh-1')
        assert.equal(JSON.stringify(person).includes('refresh-2'), false)
    } finally {
        await server.close()
    }
})

test('a store that cannot be read fails closed, and a store that cannot write stays session-only', async () => {
    const server = await serveAuth()
    try {
        const broken = {
            get: async () => {
                throw new Error('keychain')
            },
            set: async () => {},
            remove: async () => {},
        }
        const request = clientFor(broken)
        await assert.rejects(request('address'), /could not read the saved/)
        const memory = memoryStore()
        const session = createSession({
            mode: 'device',
            store: {
                get: (key) => memory.get(key),
                set: async () => {
                    throw new Error('full')
                },
                remove: (key) => memory.remove(key),
            },
        })
        session.bind(server.origin)
        const person = await session.signIn(user.email, password)
        assert.equal(person.sessionOnly, true)
        assert.equal(await memory.get(refreshKey(server.origin)), null)
    } finally {
        await server.close()
    }
})

test('an account switch does not keep the previous user, and a space change ends a held request', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let entered
    const started = new Promise((resolve) => {
        entered = resolve
    })
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' ? undefined : await body(req)
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, payload.email === other.email ? other : user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/spaces/space-a/bots') {
            entered()
            await held
            send(res, 200, [])
            return
        }
        if (url.pathname === '/api/spaces/space-b/bots') {
            send(res, 200, [])
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = clientFor(memoryStore())
    try {
        await request('login', { address: server.origin, email: user.email, password })
        const pending = request('bots', { account: user.email, space: 'space-a' })
        await started
        await request('bots', { account: user.email, space: 'space-b' }).catch(() => {})
        release()
        await assert.rejects(pending, /session changed|another space/)
        const switched = clientFor(memoryStore())
        await switched('login', { address: server.origin, email: user.email, password })
        await switched('login', { address: server.origin, email: other.email, password })
        await assert.rejects(switched('bots', { account: user.email, space: 'space-a' }), /another account/)
    } finally {
        release()
        await server.close()
    }
})

test('a call scope ends on reset and never puts a bearer on the origin or thread', async () => {
    const server = await serveAuth()
    const session = createSession({ mode: 'device', store: memoryStore() })
    try {
        session.bind(server.origin)
        await session.signIn(user.email, password)
        session.useSpace(user.email, 'space-a')
        let ended = 0
        const scope = createSessionCallScope(session, {
            threadId: 'thread-1',
            head: 'android',
            end: () => {
                ended += 1
            },
        })
        assert.equal(scope.current(), true)
        assert.equal(await scope.bearer(), 'access-1')
        assert.equal(scope.origin.includes('access-1'), false)
        assert.equal(scope.threadId.includes('access-1'), false)
        session.useSpace(user.email, 'space-b')
        assert.equal(ended, 1)
        assert.equal(scope.current(), false)
        assert.equal(await scope.bearer(), null)
        scope.release()
    } finally {
        await server.close()
    }
})

test('the attachment gateway reads scope from the session and authorizes through it', async () => {
    const server = await serveAuth()
    const session = createSession({ mode: 'device', store: memoryStore() })
    try {
        session.bind(server.origin)
        await session.signIn(user.email, password)
        session.useSpace(user.email, 'space-a')
        const gateway = createAttachmentGateway(session, {
            fetch: async () => {
                throw new Error('unused')
            },
        })
        const scope = gateway.scope()
        assert.equal(scope.origin, server.origin)
        assert.equal(scope.userId, user.userId)
        assert.equal(scope.spaceId, 'space-a')
        const auth = await gateway.authorize(scope, 'POST')
        assert.equal(auth.bearer, 'access-1')
        session.bind(server.origin)
        await session.signOut()
        assert.equal(gateway.scope(), null)
        assert.equal(await gateway.authorize(scope, 'GET'), null)
    } finally {
        await server.close()
    }
})

test('sign-out during refresh does not rewrite the saved token', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let entered
    const started = new Promise((resolve) => {
        entered = resolve
    })
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user, { cookies: ['Session=signed; Path=/'] })
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/native/refresh') {
            entered()
            await held
            send(res, 200, { accessToken: 'access-2', refreshToken: 'refresh-2', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '')
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = memoryStore()
    try {
        const first = createSession({ mode: 'device', store })
        first.bind(server.origin)
        await first.signIn(user.email, password)
        const session = createSession({ mode: 'device', store })
        session.bind(server.origin)
        const pending = session.restore()
        await started
        await session.signOut()
        release()
        assert.equal(await pending, null)
        assert.equal(session.person, null)
        assert.equal(await store.get(refreshKey(server.origin)), null)
        assert.equal(await store.get(originKey()), null)
        const restarted = createSession({ mode: 'device', store })
        assert.equal(await restarted.address(), null)
    } finally {
        release()
        await server.close()
    }
})

test('a later sign-in during refresh keeps the new refresh token', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let entered
    const started = new Promise((resolve) => {
        entered = resolve
    })
    let issued = 0
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user, { cookies: ['Session=signed; Path=/'] })
            return
        }
        if (url.pathname === '/api/native/session') {
            issued += 1
            send(res, 200, { accessToken: `access-s${issued}`, refreshToken: `refresh-s${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/native/refresh') {
            entered()
            await held
            send(res, 200, { accessToken: 'access-old', refreshToken: 'refresh-old', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            send(res, 200, user)
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = memoryStore()
    try {
        const first = createSession({ mode: 'device', store })
        first.bind(server.origin)
        await first.signIn(user.email, password)
        const session = createSession({ mode: 'device', store })
        session.bind(server.origin)
        const pending = session.restore()
        await started
        const signed = await session.signIn(user.email, password)
        release()
        await pending
        assert.equal(signed.email, user.email)
        assert.equal(await store.get(refreshKey(server.origin)), 'refresh-s2')
        const restarted = createSession({ mode: 'device', store })
        restarted.bind(server.origin)
        assert.equal((await restarted.restore())?.email, user.email)
    } finally {
        release()
        await server.close()
    }
})

test('an origin that cannot be saved is session-only, and a 429 refresh keeps the stored token', async () => {
    const server = await serveAuth()
    const memory = memoryStore()
    const store = {
        get: (key) => memory.get(key),
        set: async (key, value) => {
            if (key === originKey()) throw new Error('full')
            await memory.set(key, value)
        },
        remove: (key) => memory.remove(key),
    }
    try {
        const session = createSession({ mode: 'device', store })
        session.bind(server.origin)
        const person = await session.signIn(user.email, password)
        assert.equal(person.sessionOnly, true)
        assert.equal(await memory.get(refreshKey(server.origin)), 'refresh-1')
        const restarted = createSession({ mode: 'device', store })
        assert.equal(await restarted.address(), null)
    } finally {
        await server.close()
    }

    const limited = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/native/refresh') {
            send(res, 429, { title: 'Too many requests.' }, { type: 'application/problem+json' })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const saved = memoryStore()
    await saved.set(refreshKey(limited.origin), 'refresh-kept')
    await saved.set(originKey(), limited.origin)
    try {
        const session = createSession({ mode: 'device', store: saved })
        session.bind(limited.origin)
        await assert.rejects(session.restore(), (error) => error.status === 429)
        assert.equal(await saved.get(refreshKey(limited.origin)), 'refresh-kept')
        assert.equal(await saved.get(originKey()), limited.origin)
    } finally {
        await limited.close()
    }
})

test('logout during restore does not revive the previous person', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let entered
    const started = new Promise((resolve) => {
        entered = resolve
    })
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/native/refresh') {
            send(res, 200, { accessToken: 'access-2', refreshToken: 'refresh-2', expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            entered()
            await held
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '')
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = memoryStore()
    try {
        const first = createSession({ mode: 'device', store })
        first.bind(server.origin)
        await first.signIn(user.email, password)
        const session = createSession({ mode: 'device', store })
        session.bind(server.origin)
        const pending = session.restore()
        await started
        await session.signOut()
        release()
        assert.equal(await pending, null)
        assert.equal(session.person, null)
    } finally {
        release()
        await server.close()
    }
})

test('logout wins while restore is writing the remembered origin', async () => {
    const server = await serveAuth()
    const memory = memoryStore()
    const entered = Promise.withResolvers()
    const release = Promise.withResolvers()
    const reset = Promise.withResolvers()
    try {
        const first = createSession({ mode: 'device', store: memory })
        first.bind(server.origin)
        await first.signIn(user.email, password)
        const session = createSession({ mode: 'device', store: {
            ...memory,
            async set(key, value) {
                if (key === originKey()) {
                    entered.resolve()
                    await release.promise
                }
                await memory.set(key, value)
            },
        } })
        session.bind(server.origin)
        const restoring = session.restore()
        await entered.promise
        session.onReset(() => reset.resolve())
        const logout = session.signOut()
        await reset.promise
        release.resolve()
        assert.equal(await restoring, null)
        await logout
        assert.equal(session.person, null)
        assert.equal(await memory.get(originKey()), null)
        assert.equal(await memory.get(refreshKey(server.origin)), null)
    } finally {
        release.resolve()
        await server.close()
    }
})
