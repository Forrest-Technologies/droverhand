import { createApiTransport, implementedActions } from '../src/actions.ts'
import { applePushOptions } from '../src/applePush.ts'
import { bindAppleHttp } from '../src/appleFetch.ts'
import { bindExpoNative, expoPushTokenUrl } from '../src/expoNative.ts'
import { pushActions } from '../src/pushHandlers.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { memoryStore } from '../src/session.ts'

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
const thread = {
    id: 'thread-1',
    botId: 'bot-1',
    isMain: true,
    isShared: false,
    lastActivityAt: '2026-12-18T00:00:00Z',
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
            send(res, 200, options.sessionUser ?? user)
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
        if (url.pathname === '/api/spaces/space-a/stream' && options.ready) {
            res.writeHead(200, { 'content-type': 'text/event-stream' })
            res.write(': connected\n\n')
            options.ready.resolve()
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads') {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, [thread])
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, registrations }
}

function hostPush(extras = {}) {
    const state = { prompts: 0, reads: 0, token: tokenOne, permission: 'undetermined', pending: {} }
    return {
        state,
        configured: extras.configured ?? true,
        async readToken() {
            state.reads += 1
            if (extras.readToken) return extras.readToken(state)
            return state.token
        },
        async requestPermission() {
            state.prompts += 1
            if (extras.deny) {
                state.permission = 'denied'
                throw new Error('Notifications are off for DroverHand.')
            }
            state.permission = 'granted'
        },
        async readNativeStatus() {
            return { available: extras.available ?? true, permission: state.permission, reason: '' }
        },
        async readPendingWake() {
            return state.pending
        },
        async clearPendingWake() {
            state.pending = {}
        },
    }
}

function transport(store, push, extras = {}) {
    return createApiTransport({ mode: 'device', store, push, ...extras })
}

function assertNoSecret(value) {
    const text = typeof value === 'string' ? value : JSON.stringify(value)
    assert.equal(text.includes(tokenOne), false)
    assert.equal(text.includes(tokenTwo), false)
    assert.equal(text.includes('ExponentPushToken'), false)
}

test('typed notification actions are on the shared transport', () => {
    for (const action of pushActions) assert.equal(implementedActions.includes(action), true)
})

test('status and restore sync never prompt or register before consent', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush()
        const request = transport(store, push)
        await request('login', { address: server.origin, email: user.email, password })
        const status = await request('notifications')
        assert.equal(status.status, 'off')
        assert.equal(push.state.prompts, 0)
        assert.equal(push.state.reads, 0)
        const synced = await request('syncNotifications')
        assert.equal(synced.status, 'off')
        assert.equal(push.state.reads, 0)
        assert.equal(server.seen.some((item) => item.path === '/api/push/expo'), false)
        assertNoSecret(status)
    } finally {
        await server.close()
    }
})

test('enable asks for permission first and stays off when permission is refused', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const denied = hostPush({ deny: true })
        const request = transport(store, denied)
        await request('login', { address: server.origin, email: user.email, password })
        const refused = await request('enableNotifications')
        assert.equal(refused.status, 'off')
        assert.match(refused.problem, /off for DroverHand/)
        assert.equal(denied.state.prompts, 1)
        assert.equal(denied.state.reads, 0)
        assert.equal(server.registrations.size, 0)

        const push = hostPush()
        const next = transport(store, push)
        await next('resume', { address: server.origin })
        const enabled = await next('enableNotifications')
        assert.equal(enabled.status, 'on')
        assert.equal(push.state.prompts, 1)
        assert.equal(push.state.reads, 1)
        assertNoSecret(enabled)
        const put = server.seen.find((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(put.payload.token, tokenOne)
    } finally {
        await server.close()
    }
})

test('unconfigured builds fail closed without a permission prompt', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush({ configured: false })
        const request = transport(store, push)
        await request('login', { address: server.origin, email: user.email, password })
        const status = await request('notifications')
        assert.equal(status.status, 'unconfigured')
        const enabled = await request('enableNotifications')
        assert.equal(enabled.status, 'unconfigured')
        assert.equal(push.state.prompts, 0)
        assert.equal(push.state.reads, 0)
        assert.equal((await request('syncNotifications')).status, 'unconfigured')
        assert.equal((await request('rotateNotifications')).status, 'unconfigured')
    } finally {
        await server.close()
    }
})

test('disable, restore sync, and rotation stay bound to the opted-in account', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush()
        const request = transport(store, push)
        await request('login', { address: server.origin, email: user.email, password })
        await request('enableNotifications')
        push.state.token = tokenTwo
        const rotated = await request('rotateNotifications')
        assert.equal(rotated.status, 'on')
        assertNoSecret(rotated)
        const puts = server.seen.filter((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(puts.at(-1).payload.token, tokenTwo)
        await request('logout')
        assert.equal(server.registrations.size, 0)
        await request('login', { address: server.origin, email: other.email, password })
        assert.equal((await request('notifications')).status, 'off')
        assert.equal((await request('syncNotifications')).status, 'off')
        assert.equal((await request('rotateNotifications')).status, 'off')
        const before = push.state.reads
        assert.equal(push.state.reads, before)
    } finally {
        await server.close()
    }
})

test('resume sync refreshes an opted-in registration and ignores a later account', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush()
        const first = transport(store, push)
        await first('login', { address: server.origin, email: user.email, password })
        await first('enableNotifications')
        push.state.token = tokenTwo
        const reads = push.state.reads
        const resumed = transport(store, push)
        const person = await resumed('resume', { address: server.origin })
        assert.equal(person.account, user.email)
        assert.equal(push.state.reads, reads + 1)
        assert.equal(push.state.prompts, 1)
        const puts = server.seen.filter((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(puts.at(-1).payload.token, tokenTwo)
    } finally {
        await server.close()
    }
})

test('notification actions never send, grant, or follow untrusted targets', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush()
        const request = transport(store, push)
        await request('login', { address: server.origin, email: user.email, password })
        const scope = { account: user.email, space: 'space-a' }
        const dismissed = await request('openNotification', {
            ...scope,
            action: 'dismiss',
            data: { kind: 'wake', url: 'https://evil.example/phish', reply: secretText() },
        })
        assert.deepEqual(dismissed, { refreshInbox: false })
        const unknown = await request('openNotification', {
            ...scope,
            action: 'grant',
            data: { kind: 'wake', tool: 'shell', url: 'https://evil.example/phish' },
        })
        assert.deepEqual(unknown, { refreshInbox: false })
        const reviewed = await request('openNotification', {
            ...scope,
            action: 'reply',
            data: {
                kind: 'wake',
                url: 'https://evil.example/phish',
                thread: 'thread-1',
                reply: secretText(),
                approve: true,
            },
        })
        assert.equal(reviewed.refreshInbox, true)
        assert.equal('url' in reviewed, false)
        assert.equal('reply' in reviewed, false)
        assert.equal(
            server.seen.some((item) => item.method === 'POST' && /messages|approve|grant|tools/.test(item.path)),
            false,
        )
    } finally {
        await server.close()
    }
})

function secretText() {
    return 'private-reply-text-must-not-cross'
}

test('notification taps refresh the inbox and ignore untrusted targets', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush()
        const request = transport(store, push)
        const signedOut = await request('openNotification', {
            data: { kind: 'wake', url: 'https://evil.example/phish', thread: 'thread-1' },
        })
        assert.deepEqual(signedOut, { refreshInbox: false })
        await request('login', { address: server.origin, email: user.email, password })
        const opened = await request('openNotification', {
            account: user.email,
            space: 'space-a',
            data: { kind: 'wake', url: 'https://evil.example/phish', thread: 'thread-1', target: '/spaces/other' },
        })
        assert.equal(opened.refreshInbox, true)
        assert.equal(opened.threads[0].id, 'thread-1')
        assert.equal('url' in opened, false)
        assert.equal(server.seen.some((item) => item.path === '/api/spaces/space-a/threads'), true)
        const ignored = await request('openNotification', {
            account: user.email,
            space: 'space-a',
            data: { kind: 'run.finished', url: 'https://evil.example' },
        })
        assert.deepEqual(ignored, { refreshInbox: false })
    } finally {
        await server.close()
    }
})

test('offline registration does not mark notifications on', async () => {
    const server = await servePush()
    try {
        const store = memoryStore()
        const push = hostPush()
        const request = transport(store, push, {
            fetch: async (url, init) => {
                if (String(url).includes('/api/push/expo') && init.method === 'PUT') {
                    throw new TypeError('offline')
                }
                return fetch(url, init)
            },
        })
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(() => request('enableNotifications'), /Couldn’t connect/)
        assert.equal((await request('notifications')).status, 'off')
        assert.equal(server.registrations.size, 0)
    } finally {
        await server.close()
    }
})

test('a permission prompt cannot grant notifications to a later account', async () => {
    const server = await servePush()
    const started = Promise.withResolvers()
    const granted = Promise.withResolvers()
    try {
        const push = hostPush()
        push.requestPermission = () => {
            started.resolve()
            return granted.promise
        }
        const request = transport(memoryStore(), push)
        await request('login', { address: server.origin, email: user.email, password })
        const pending = request('enableNotifications')
        await started.promise
        await request('login', { address: server.origin, email: other.email, password })
        granted.resolve()
        await assert.rejects(pending, /session changed/)
        assert.equal(push.state.reads, 0)
        assert.equal(server.registrations.size, 0)
        assert.equal((await request('notifications')).status, 'off')
    } finally {
        granted.resolve()
        await server.close()
    }
})

test('a cold wake is consumed by the first authenticated inbox load', async () => {
    const server = await servePush()
    try {
        const push = hostPush()
        push.state.pending = { kind: 'wake' }
        const request = transport(memoryStore(), push)
        await request('openNotification')
        await request('login', { address: server.origin, email: user.email, password })
        assert.deepEqual(push.state.pending, { kind: 'wake' })
        const threads = await request('inbox', { account: user.email, space: 'space-a' })
        assert.equal(threads[0].id, 'thread-1')
        assert.deepEqual(push.state.pending, {})
        assert.equal(server.seen.filter(item => item.path === '/api/spaces/space-a/threads').length, 1)
    } finally {
        await server.close()
    }
})

test('a live wake invalidates the active inbox without passing payload targets to subscribers', async () => {
    const ready = Promise.withResolvers()
    const server = await servePush({ ready })
    const request = transport(memoryStore(), hostPush())
    const scope = { account: user.email, space: 'space-a', subscription: 11 }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        const events = []
        const watching = request('signals', scope, event => events.push(event))
        await ready.promise
        await request('openNotification', { data: { kind: 'wake', threadId: 'ignored' } })
        assert.deepEqual(events, [{ kind: 'thread.changed' }])
        assert.equal(server.seen.some(item => item.path.endsWith('/threads')), false)
        await request('unwatch', scope)
        await watching
        await request('openNotification', { data: { kind: 'wake' } })
        assert.equal(events.length, 1)
    } finally {
        await server.close()
    }
})

test('notification preferences reject stale account and space requests before device or server access', async () => {
    const server = await servePush()
    try {
        const push = hostPush()
        const request = transport(memoryStore(), push)
        await request('login', { address: server.origin, email: user.email, password })
        const scope = { account: user.email, space: 'space-a' }
        assert.equal((await request('notifications', scope)).status, 'off')
        for (const action of ['notifications', 'enableNotifications', 'disableNotifications']) {
            await assert.rejects(request(action, { ...scope, account: other.email }), /another account/)
            await assert.rejects(request(action, { ...scope, space: 'space-b' }), /another space/)
            await assert.rejects(request(action, { space: scope.space }), /account and a space/)
        }
        assert.equal(push.state.prompts, 0)
        assert.equal(push.state.reads, 0)
        assert.equal(server.seen.some((item) => item.path.startsWith('/api/push/')), false)
        assert.equal((await request('enableNotifications', scope)).status, 'on')
        assert.equal((await request('disableNotifications', scope)).status, 'off')
        assert.equal(server.registrations.size, 0)
    } finally {
        await server.close()
    }
})

test('a delayed device status cannot cross an account change', async () => {
    const server = await servePush()
    const started = Promise.withResolvers()
    const status = Promise.withResolvers()
    try {
        const push = hostPush()
        push.readNativeStatus = () => {
            started.resolve()
            return status.promise
        }
        const request = transport(memoryStore(), push)
        await request('login', { address: server.origin, email: user.email, password })
        const pending = request('notifications', { account: user.email, space: 'space-a' })
        await started.promise
        await request('login', { address: server.origin, email: other.email, password })
        status.resolve({ available: true, permission: 'granted' })
        await assert.rejects(pending, /session changed/)
        assert.equal(push.state.prompts, 0)
    } finally {
        status.resolve()
        await server.close()
    }
})

test('a server with mobile notifications disabled never appears registered in Preferences', async () => {
    const server = await servePush({ unconfigured: true })
    try {
        const push = hostPush()
        const request = transport(memoryStore(), push)
        await request('login', { address: server.origin, email: user.email, password })
        const scope = { account: user.email, space: 'space-a' }
        await assert.rejects(request('enableNotifications', scope), /This app cannot turn notifications on yet/)
        const state = await request('notifications', scope)
        assert.equal(state.status, 'off')
        assert.equal(state.permission, 'granted')
        assert.equal(push.state.prompts, 1)
        assert.equal(server.registrations.size, 0)
    } finally {
        await server.close()
    }
})

test('Apple opt-in reaches the server without Web Crypto and reuses the saved installation', async t => {
    const server = await servePush()
    t.after(() => {
        bindAppleHttp(undefined)
        bindExpoNative(undefined)
        return server.close()
    })
    const installation = crypto.randomUUID()
    const deviceId = crypto.randomUUID()
    const deviceToken = crypto.randomUUID().replaceAll('-', '')
    const steps = []
    let permission = 'undetermined'
    let token = tokenOne
    const native = {
        async status() {
            return { available: true, permission, applicationId: 'ai.droverhand.client', deviceId, development: false }
        },
        async requestPermission() {
            steps.push('prompt')
            permission = 'granted'
            return { permission }
        },
        async openNotificationSettings() {
            steps.push('settings')
            permission = 'granted'
        },
        async registerRemote() {
            assert.equal(permission, 'granted')
            steps.push('apns')
            return { type: 'ios', deviceToken }
        },
        async createInstallationId() {
            steps.push('uuid')
            return installation
        },
    }
    bindExpoNative(native, { projectId: crypto.randomUUID() })
    let read = false
    bindAppleHttp({
        async open({ id, url, method, headers, body }) {
            assert.equal(url, expoPushTokenUrl)
            assert.equal(method, 'POST')
            assert.equal(headers.authorization, undefined)
            assert.equal(headers.cookie, undefined)
            assert.equal(JSON.parse(body).deviceToken, deviceToken)
            steps.push('expo')
            read = false
            return { id, status: 200, headers: {}, setCookies: [] }
        },
        async read() {
            if (read) return { done: true }
            read = true
            const body = JSON.stringify({ data: { expoPushToken: token } })
            return { done: false, chunk: Buffer.from(body).toString('base64') }
        },
        async cancel() {},
    })
    const request = transport(memoryStore(), applePushOptions(native))
    await request('login', { address: server.origin, email: user.email, password })
    const original = Object.getOwnPropertyDescriptor(globalThis, 'crypto')
    Object.defineProperty(globalThis, 'crypto', { configurable: true, value: undefined })
    try {
        const enabled = await request('enableNotifications')
        assert.equal(enabled.status, 'on')
        assertNoSecret(enabled)
        assert.deepEqual(steps.splice(0), ['prompt', 'apns', 'expo', 'uuid'])
        assert.equal(server.registrations.get(installation), tokenOne)
        token = tokenTwo
        await request('rotateNotifications')
        assert.equal(server.registrations.get(installation), tokenTwo)
        assert.deepEqual(steps.splice(0), ['apns', 'expo'])
        await request('disableNotifications')
        assert.equal(server.registrations.size, 0)
        permission = 'denied'
        assert.equal((await request('notifications')).permission, 'denied')
        assert.deepEqual(steps, [])
        assert.equal((await request('enableNotifications')).status, 'on')
        assert.deepEqual(steps, ['settings', 'apns', 'expo'])
        assert.equal(server.registrations.get(installation), tokenTwo)
    } finally {
        Object.defineProperty(globalThis, 'crypto', original)
    }
})
