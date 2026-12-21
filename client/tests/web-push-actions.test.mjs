import { notificationPreference } from '../src/notificationPreference.ts'
import { createApiTransport } from '../src/actions.ts'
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
const vapid = Buffer.from('vapid-public-key-bytes-for-tests!!').toString('base64url')
const scope = { account: user.email, space: user.spaces[0].id }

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

function send(res, status, value, cookies = []) {
    res.writeHead(status, { 'content-type': 'application/json', 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

async function servePush() {
    const seen = []
    const devices = new Map()
    let signed = null
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname, payload })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', ['XSRF-TOKEN=anti; Path=/'])
            return
        }
        if (url.pathname === '/api/sign-in') {
            signed = payload.email === other.email ? other : user
            send(res, 200, signed, ['Session=signed; Path=/'])
            return
        }
        if (url.pathname === '/api/session') {
            if (!signed) {
                send(res, 401, { title: 'Sign in again.' })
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
            send(res, 200, { publicKey: vapid, problem: null })
            return
        }
        if (url.pathname === '/api/push/device' && req.method === 'PUT') {
            devices.set(signed.userId, payload)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/off') {
            if (signed) devices.delete(signed.userId)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/state') {
            const row = signed ? devices.get(signed.userId) : undefined
            send(res, 200, { on: Boolean(row && row.endpoint === payload.endpoint), accountId: signed?.userId ?? null })
            return
        }
        if (url.pathname === '/api/push/wake') {
            send(res, 200, {
                body: 'Ada finished.',
                threadId,
                spaceId: user.spaces[0].id,
                botId: '44444444-4444-4444-8444-444444444444',
                isMain: true,
                notifies: true,
            })
            return
        }
        if (url.pathname === `/api/spaces/${user.spaces[0].id}/threads/${threadId}`) {
            send(res, 200, { id: threadId })
            return
        }
        if (url.pathname === `/api/spaces/${user.spaces[0].id}/threads`) {
            send(res, 200, [{ id: threadId, botId: '44444444-4444-4444-8444-444444444444', isMain: true, isShared: false, lastActivityAt: '2026-12-18T00:00:00Z' }])
            return
        }
        send(res, 404, { title: 'Missing.' })
    })
    return { ...server, seen, devices }
}

function fakeHost() {
    const state = { permission: 'default', prompts: 0, subscription: null }
    const consent = memoryConsent()
    return {
        state,
        consent,
        supported: () => true,
        permission: () => state.permission,
        async requestPermission() {
            state.prompts += 1
            state.permission = 'granted'
            return 'granted'
        },
        needsHomeScreen: () => false,
        async registration() {
            return {
                async getSubscription() {
                    return state.subscription
                },
                async subscribe() {
                    state.subscription = {
                        endpoint,
                        publicKey: 'public-key-a',
                        authSecret: 'auth-secret-a',
                        applicationServerKey: null,
                        async unsubscribe() {
                            state.subscription = null
                            return true
                        },
                    }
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

function transport(server, host) {
    return createApiTransport({
        mode: 'browser',
        pageOrigin: server.origin,
        fetch: cookieFetch(),
        readAntiforgery: () => 'anti',
        webPush: host,
    })
}

test('browser notification actions use web push and never prompt before enable', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const request = transport(server, host)
        await request('login', { address: server.origin, email: user.email, password })
        const status = await request('notifications', scope)
        assert.equal(status.status, 'off')
        assert.equal(status.available, true)
        assert.equal(status.permission, 'undetermined')
        assert.equal(notificationPreference(status, 'notifications', 'web').action, 'enableNotifications')
        assert.equal(host.state.prompts, 0)
        assert.equal((await request('syncNotifications')).status, 'off')
        const enabled = await request('enableNotifications', scope)
        assert.equal(enabled.status, 'on')
        assert.equal(host.state.prompts, 1)
        assert.deepEqual(enabled, { status: 'on', problem: null, available: true, permission: 'granted' })
        await request('logout')
        assert.equal(server.devices.size, 0)
        const off = server.seen.findIndex((item) => item.path === '/api/push/device/off')
        const out = server.seen.findIndex((item) => item.path === '/api/sign-out')
        assert.equal(off >= 0 && off < out, true)
    } finally {
        await server.close()
    }
})

test('browser openNotification returns an authorized chat path and native payloads stay ignored', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const request = transport(server, host)
        await request('login', { address: server.origin, email: user.email, password })
        await request('enableNotifications', scope)
        const opened = await request('openNotification', {
            data: { kind: 'run.finished', thread: threadId, user: user.userId, url: 'https://evil.example' },
        })
        assert.equal(opened.refreshInbox, true)
        assert.equal(opened.path, `/chats/${threadId}`)
        assert.equal('url' in opened, false)
        const native = await request('openNotification', { data: { kind: 'wake' } })
        assert.deepEqual(native, { refreshInbox: false })
    } finally {
        await server.close()
    }
})

test('stale account and space requests never prompt or register', async () => {
    const server = await servePush()
    try {
        const host = fakeHost()
        const request = transport(server, host)
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(request('enableNotifications', { ...scope, account: other.email }), /another account/)
        await assert.rejects(request('notifications', { ...scope, space: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb' }), /another space/)
        assert.equal(host.state.prompts, 0)
        assert.equal(server.devices.size, 0)
    } finally {
        await server.close()
    }
})

test('native device transport still ignores browser web push', async () => {
    const request = createApiTransport({
        mode: 'device',
        store: {
            async get() {
                return null
            },
            async set() {},
            async remove() {},
        },
        push: { configured: false, readToken: async () => null },
    })
    assert.equal((await request('notifications')).status, 'unconfigured')
})
