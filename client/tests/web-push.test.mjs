import { createWebPush, readWebWake, sameOriginChatUrl } from '../src/push/index.ts'
import { createSession } from '../src/session.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'

const password = crypto.randomUUID()
const user = {
    userId: '11111111-1111-4111-8111-111111111111',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [{ id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
}
const other = {
    userId: '22222222-2222-4222-8222-222222222222',
    email: 'bea@example.com',
    displayName: 'Bea',
    spaces: [{ id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'member' }],
}
const threadId = '33333333-3333-4333-8333-333333333333'
const endpoint = 'https://push.example.test/device-a'
const publicKey = 'public-key-a'
const authSecret = 'auth-secret-a'
const vapid = Buffer.from('vapid-public-key-bytes-for-tests!!').toString('base64url')

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    return {
        origin: `http://127.0.0.1:${server.address().port}`,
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
    res.writeHead(status, { 'content-type': type, 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

async function servePush(options = {}) {
    const seen = []
    const devices = new Map()
    let signed = null
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname, payload, cookie: req.headers.cookie ?? null })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            signed = payload.email === other.email ? other : user
            send(res, 200, signed, { cookies: ['Session=signed; Path=/'] })
            return
        }
        if (url.pathname === '/api/session') {
            if (!signed) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, signed)
            return
        }
        if (url.pathname === '/api/sign-out') {
            signed = null
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/key') {
            if (options.unconfigured) {
                send(res, 200, { publicKey: null, problem: 'Notifications require a public HTTPS address and a signing key.' })
                return
            }
            send(res, 200, { publicKey: vapid, problem: null })
            return
        }
        if (url.pathname === '/api/push/device' && req.method === 'PUT') {
            if (!signed) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            devices.set(signed.userId, payload)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/move' && req.method === 'POST') {
            if (!signed) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            devices.set(signed.userId, payload.device)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/off' && req.method === 'POST') {
            if (signed) devices.delete(signed.userId)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/state' && req.method === 'POST') {
            const row = signed ? devices.get(signed.userId) : undefined
            send(res, 200, { on: Boolean(row && row.endpoint === payload.endpoint), accountId: signed?.userId ?? null })
            return
        }
        if (url.pathname === '/api/push/wake') {
            if (!signed) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            if (url.searchParams.get('user') !== signed.userId) {
                send(res, 409, { title: 'This wake belongs to another person.' }, { type: 'application/problem+json' })
                return
            }
            if (options.wakeStatus) {
                send(res, options.wakeStatus, { title: 'Wake refused.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, {
                body: 'Ada finished.',
                botId: '44444444-4444-4444-8444-444444444444',
                threadId,
                isMain: true,
                spaceId: user.spaces[0].id,
                notifies: true,
            })
            return
        }
        if (url.pathname === `/api/spaces/${user.spaces[0].id}/threads/${threadId}`) {
            if (!signed || options.forbidThread) {
                send(res, options.forbidThread ? 404 : 401, { title: 'Missing.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, { id: threadId, botId: '44444444-4444-4444-8444-444444444444', isMain: true })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, devices }
}

function fakeHost(extras = {}) {
    const state = {
        permission: extras.permission ?? 'default',
        prompts: 0,
        subscription: extras.subscription ?? null,
        registered: extras.registered ?? true,
        supported: extras.supported ?? true,
        homeScreen: extras.homeScreen ?? false,
    }
    const consent = extras.consent ?? memoryConsent()
    return {
        state,
        consent,
        supported: () => state.supported,
        permission: () => state.permission,
        async requestPermission() {
            state.prompts += 1
            if (extras.deny) {
                state.permission = 'denied'
                return 'denied'
            }
            state.permission = 'granted'
            return 'granted'
        },
        needsHomeScreen: () => state.homeScreen,
        async registration() {
            if (!state.registered) return null
            return {
                async getSubscription() {
                    return state.subscription
                },
                async subscribe() {
                    state.subscription = subscription(extras.endpoint ?? endpoint, state)
                    return state.subscription
                },
            }
        },
    }
}

function memoryConsent() {
    const values = new Map()
    return {
        async consented(owner) {
            return values.get(`c:${owner.origin}:${owner.userId}`) === 'on'
        },
        async remember(owner) {
            values.set(`c:${owner.origin}:${owner.userId}`, 'on')
        },
        async forget(owner) {
            values.delete(`c:${owner.origin}:${owner.userId}`)
            values.delete(`e:${owner.origin}:${owner.userId}`)
        },
        async endpoint(owner) {
            return values.get(`e:${owner.origin}:${owner.userId}`) ?? null
        },
        async rememberEndpoint(owner, value) {
            values.set(`e:${owner.origin}:${owner.userId}`, value)
        },
    }
}

function subscription(value, state) {
    return {
        endpoint: value,
        publicKey,
        authSecret,
        applicationServerKey: null,
        async unsubscribe() {
            if (state) state.subscription = null
            return true
        },
    }
}

function cookieFetch() {
    const jar = new Map()
    return async (url, init) => {
        const headers = new Headers(init.headers)
        if (jar.size) headers.set('cookie', [...jar].map(([name, value]) => `${name}=${value}`).join('; '))
        const response = await fetch(url, { ...init, headers })
        for (const cookie of response.headers.getSetCookie?.() ?? []) {
            const pair = cookie.split(';', 1)[0]
            const eq = pair.indexOf('=')
            if (eq > 0) jar.set(pair.slice(0, eq), pair.slice(eq + 1))
        }
        return response
    }
}

async function signedIn(server, host) {
    const session = createSession({
        mode: 'browser',
        pageOrigin: server.origin,
        fetch: cookieFetch(),
        readAntiforgery: () => 'anti',
    })
    session.bind(server.origin)
    await session.signIn(user.email, password)
    return { session, push: createWebPush({ session, host }) }
}

function assertNoSecret(value) {
    const text = typeof value === 'string' ? value : JSON.stringify(value)
    for (const secret of [endpoint, publicKey, authSecret, vapid]) {
        assert.equal(text.includes(secret), false)
    }
}

test('wake payloads accept only kind, thread, and user', () => {
    assert.deepEqual(readWebWake({ kind: 'run.finished', thread: threadId, user: user.userId, url: 'https://evil.example' }, true), {
        refreshInbox: true,
        wake: { kind: 'run.finished', thread: threadId, user: user.userId },
    })
    assert.deepEqual(readWebWake({ kind: 'wake', thread: threadId, user: user.userId }, true), { refreshInbox: false })
    assert.deepEqual(readWebWake({ kind: 'run.finished', thread: 'nope', user: user.userId }, true), { refreshInbox: false })
    assert.deepEqual(readWebWake({ kind: 'run.finished', thread: threadId, user: user.userId }, false), { refreshInbox: false })
    assert.equal(sameOriginChatUrl('https://app.example', threadId), `https://app.example/chats/${threadId}`)
    assert.equal(sameOriginChatUrl('https://app.example', '../admin'), null)
})

test('status and restore sync never prompt or register before consent', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const { push } = await signedIn(server, host)
        const status = await push.state()
        assert.equal(status.status, 'off')
        assert.equal(host.state.prompts, 0)
        assert.equal((await push.sync()).status, 'off')
        assert.equal(host.state.prompts, 0)
        assert.equal(server.seen.some((item) => item.path === '/api/push/device'), false)
        assertNoSecret(status)
    } finally {
        await server.close()
    }
})

test('enable checks permission before subscribing and stays off when permission is refused', async () => {
    const server = await servePush()
    try {
        const denied = fakeHost({ deny: true })
        const first = await signedIn(server, denied)
        const refused = await first.push.enable()
        assert.equal(refused.status, 'off')
        assert.match(refused.problem, /Allow notifications/)
        assert.equal(denied.state.prompts, 1)
        assert.equal(server.devices.size, 0)

        const host = fakeHost()
        const next = await signedIn(server, host)
        const enabled = await next.push.enable()
        assert.equal(enabled.status, 'on')
        assert.equal(host.state.prompts, 1)
        assertNoSecret(enabled)
        const put = server.seen.find((item) => item.method === 'PUT' && item.path === '/api/push/device')
        assert.equal(put.payload.endpoint, endpoint)
        assert.equal(put.payload.publicKey, publicKey)
        assert.equal(put.payload.authSecret, authSecret)
    } finally {
        await server.close()
    }
})

test('missing worker, home screen, and an unconfigured server fail closed without a prompt', async () => {
    const server = await servePush({ unconfigured: true })
    try {
        const missing = fakeHost({ registered: false })
        const one = await signedIn(server, missing)
        assert.equal((await one.push.state()).status, 'unconfigured')
        assert.equal((await one.push.enable()).status, 'unconfigured')
        assert.equal(missing.state.prompts, 0)

        const home = fakeHost({ homeScreen: true })
        const two = await signedIn(server, home)
        assert.equal((await two.push.enable()).status, 'unconfigured')
        assert.equal(home.state.prompts, 0)

        const host = fakeHost()
        const three = await signedIn(server, host)
        await assert.rejects(() => three.push.enable(), /public HTTPS address|cannot turn notifications on/)
        assert.equal((await three.push.state()).status, 'unconfigured')
        assert.equal(host.state.prompts, 0)
        assert.equal(server.devices.size, 0)
    } finally {
        await server.close()
    }
})

test('disable, leave, and a later account do not keep the previous registration', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const first = await signedIn(server, host)
        await first.push.enable()
        await first.push.leave()
        assert.equal(server.devices.size, 0)
        assert.equal(host.state.subscription, null)

        await first.session.signIn(other.email, password)
        const second = createWebPush({ session: first.session, host })
        assert.equal((await second.state()).status, 'off')
        assert.equal((await second.sync()).status, 'off')
        assert.equal(host.state.prompts, 1)
        assert.equal(server.devices.size, 0)
    } finally {
        await server.close()
    }
})

test('enable replaces a leftover subscription that this account did not opt into', async () => {
    const server = await servePush()
    try {
        const host = fakeHost({ permission: 'granted' })
        const leftover = subscription('https://push.example.test/leftover', host.state)
        let ended = 0
        leftover.unsubscribe = async () => {
            ended += 1
            host.state.subscription = null
            return true
        }
        host.state.subscription = leftover
        const { push } = await signedIn(server, host)
        const enabled = await push.enable()
        assert.equal(enabled.status, 'on')
        assert.equal(ended, 1)
        assert.equal(server.devices.get(user.userId).endpoint, endpoint)
        assertNoSecret(enabled)
    } finally {
        await server.close()
    }
})

test('open returns only an authorized chat path and ignores payload URLs', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const { push } = await signedIn(server, host)
        await push.enable()
        const opened = await push.open({
            kind: 'run.finished',
            thread: threadId,
            user: user.userId,
            url: 'https://evil.example/phish',
        })
        assert.deepEqual(opened, { refreshInbox: true, path: `/chats/${threadId}` })
        const refused = await push.open({
            kind: 'run.finished',
            thread: threadId,
            user: other.userId,
            url: 'https://evil.example/phish',
        })
        assert.deepEqual(refused, { refreshInbox: true })
        assert.equal('url' in refused, false)
    } finally {
        await server.close()
    }
})

test('an unauthorized thread does not produce a chat path', async () => {
    const server = await servePush({ forbidThread: true })
    try {
        const host = fakeHost()
        const { push } = await signedIn(server, host)
        await push.enable()
        const opened = await push.open({ kind: 'run.finished', thread: threadId, user: user.userId })
        assert.deepEqual(opened, { refreshInbox: true })
    } finally {
        await server.close()
    }
})

test('offline registration does not mark notifications on', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const session = createSession({
            mode: 'browser',
            pageOrigin: server.origin,
            fetch: async (url, init) => {
                if (String(url).includes('/api/push/device') && init.method === 'PUT') throw new TypeError('offline')
                return cookieFetch()(url, init)
            },
            readAntiforgery: () => 'anti',
        })
        session.bind(server.origin)
        await session.signIn(user.email, password)
        const push = createWebPush({ session, host })
        await assert.rejects(() => push.enable(), /Couldn’t connect/)
        assert.equal((await push.state()).status, 'off')
        assert.equal(server.devices.size, 0)
    } finally {
        await server.close()
    }
})

test('a permission prompt cannot grant notifications to a later account', async () => {
    const server = await servePush()
    const started = Promise.withResolvers()
    const granted = Promise.withResolvers()
    try {
        const host = fakeHost()
        host.requestPermission = () => {
            host.state.prompts += 1
            started.resolve()
            return granted.promise
        }
        const { session, push } = await signedIn(server, host)
        const pending = push.enable()
        await started.promise
        await session.signIn(other.email, password)
        granted.resolve('granted')
        await assert.rejects(pending, /session changed/)
        assert.equal(server.devices.size, 0)
        assert.equal((await createWebPush({ session, host }).state()).status, 'off')
    } finally {
        granted.resolve('granted')
        await server.close()
    }
})
