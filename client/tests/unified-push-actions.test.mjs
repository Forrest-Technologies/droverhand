import { createApiTransport, implementedActions } from '../src/actions.ts'
import { pushActions } from '../src/pushHandlers.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import http from 'node:http'
import { memoryStore } from '../src/session.ts'

const password = crypto.randomUUID()
const token = `ExponentPushToken[${crypto.randomUUID()}]`
const user = {
    userId: '11111111-1111-4111-8111-111111111111',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [{ id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
}
const distributor = { id: 'org.example.distributor', name: 'Example' }
const endpoint = 'https://push.example.invalid/up/1'
const publicKey = 'BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM'
const authSecret = randomBytes(16).toString('base64url')
const vapid = 'BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM'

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

function send(res, status, value, { cookies = [] } = {}) {
    res.writeHead(status, { 'content-type': 'application/json', 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

async function serve(options = {}) {
    const seen = []
    const devices = new Map()
    const expo = new Map()
    let issued = 0
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname, headers: req.headers, payload })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user, { cookies: ['Session=signed; Path=/'] })
            return
        }
        if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
            issued += 1
            send(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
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
        if (url.pathname === '/api/push/key') {
            send(res, 200, { publicKey: vapid, problem: null })
            return
        }
        if (url.pathname === '/api/push/expo' && req.method === 'PUT') {
            expo.set(payload.installationId, payload.token)
            send(res, 204, '')
            return
        }
        if (url.pathname.startsWith('/api/push/expo/') && req.method === 'DELETE') {
            expo.delete(url.pathname.slice('/api/push/expo/'.length))
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device' && req.method === 'PUT') {
            devices.set(payload.endpoint, payload)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/move' && req.method === 'POST') {
            devices.delete(payload.previousEndpoint)
            devices.set(payload.device.endpoint, payload.device)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/off' && req.method === 'POST') {
            devices.delete(payload.endpoint)
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/push/device/state' && req.method === 'POST') {
            send(res, 200, { on: devices.has(payload.endpoint), accountId: user.userId })
            return
        }
        if (url.pathname === '/api/push/wake') {
            if (options.wakeStatus) {
                send(res, options.wakeStatus, { title: 'refused' })
                return
            }
            send(res, 200, { threadId: url.searchParams.get('thread'), spaceId: 'space-a', text: 'Changed' })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads') {
            send(res, 200, [])
            return
        }
        send(res, 404, { title: 'missing' })
    })
    return { ...server, seen, devices, expo }
}

function unifiedHost(overrides = {}) {
    const state = {
        available: true,
        permission: 'undetermined',
        distributors: [distributor],
        selected: undefined,
        installed: false,
        endpoint: undefined,
        reported: undefined,
        registers: 0,
        permissionAsks: 0,
        ...overrides,
    }
    return {
        state,
        available: () => state.available,
        async distributors() {
            return state.distributors
        },
        async status() {
            return {
                available: state.available,
                permission: state.permission,
                selected: state.selected,
                installed: state.installed,
                endpoint: state.endpoint,
                reported: state.reported,
                unreported: Boolean(state.endpoint && state.reported && state.endpoint !== state.reported),
            }
        },
        async requestPermission() {
            state.permissionAsks += 1
            if (state.permission === 'undetermined') state.permission = 'granted'
            return state.permission
        },
        async register(id) {
            state.registers += 1
            state.selected = id
            state.installed = true
            state.endpoint = endpoint
            return { endpoint, publicKey, authSecret }
        },
        async subscription() {
            return state.endpoint ? { endpoint: state.endpoint, publicKey, authSecret } : null
        },
        async markReported(value) {
            state.reported = value
        },
        async unregister() {
            state.selected = undefined
            state.installed = false
            state.endpoint = undefined
            state.reported = undefined
        },
        async readPendingWake() {
            return {}
        },
        async clearPendingWake() {},
    }
}

async function signedIn(server, host, push = {}) {
    const store = memoryStore()
    const request = createApiTransport({
        mode: 'device',
        store,
        fetch: globalThis.fetch,
        push: {
            configured: true,
            readToken: async () => token,
            requestPermission: async () => {},
            readNativeStatus: async () => ({ available: true, permission: 'granted', reason: '' }),
            ...push,
        },
        unifiedPush: host,
    })
    await request('login', { address: server.origin, email: user.email, password })
    await request('notifications', { account: user.email, space: 'space-a' })
    return { request, store }
}

test('the new UnifiedPush actions are registered', () => {
    assert.ok(implementedActions.includes('unifiedPushOptions'))
    assert.ok(implementedActions.includes('enableUnifiedPush'))
    assert.ok(pushActions.includes('unifiedPushOptions'))
    assert.ok(pushActions.includes('enableUnifiedPush'))
})

test('Expo remains the default and UnifiedPush never starts on its own', async () => {
    const server = await serve()
    const host = unifiedHost()
    try {
        const { request } = await signedIn(server, host)
        const off = await request('notifications', { account: user.email, space: 'space-a' })
        assert.equal(off.status, 'off')
        assert.equal(off.available, true)
        const options = await request('unifiedPushOptions', { account: user.email, space: 'space-a' })
        assert.deepEqual(options, { distributors: [distributor] })
        assert.equal(host.state.registers, 0)
        const enabled = await request('enableNotifications', { account: user.email, space: 'space-a' })
        assert.equal(enabled.status, 'on')
        assert.equal(host.state.registers, 0)
        assert.equal(server.expo.size, 1)
        const blocked = await request('enableUnifiedPush', {
            account: user.email,
            space: 'space-a',
            distributor: distributor.id,
        })
        assert.equal(blocked.status, 'on')
        assert.match(blocked.problem, /Turn off notifications/)
        assert.equal(host.state.registers, 0)
    } finally {
        await server.close()
    }
})

test('enableUnifiedPush is explicit, keeps secrets out of results, and blocks Expo until turn off', async () => {
    const server = await serve()
    const host = unifiedHost()
    try {
        const { request } = await signedIn(server, host)
        const enabled = await request('enableUnifiedPush', {
            account: user.email,
            space: 'space-a',
            distributor: distributor.id,
        })
        assert.equal(enabled.status, 'on')
        assert.equal(enabled.available, true)
        assert.equal(enabled.permission, 'granted')
        assert.equal(JSON.stringify(enabled).includes(endpoint), false)
        assert.equal(JSON.stringify(enabled).includes(authSecret), false)
        const options = await request('unifiedPushOptions', { account: user.email, space: 'space-a' })
        assert.equal(options.selected, distributor.id)
        const notifications = await request('notifications', { account: user.email, space: 'space-a' })
        assert.equal(notifications.status, 'on')
        assert.equal(notifications.permission, 'granted')
        const expo = await request('enableNotifications', { account: user.email, space: 'space-a' })
        assert.match(expo.problem, /Turn off notifications/)
        assert.equal(server.expo.size, 0)
        const other = await request('enableUnifiedPush', {
            account: user.email,
            space: 'space-a',
            distributor: 'org.other.distributor',
        })
        assert.match(other.problem, /Turn off notifications/)
        await request('disableNotifications', { account: user.email, space: 'space-a' })
        const after = await request('notifications', { account: user.email, space: 'space-a' })
        assert.equal(after.status, 'off')
        assert.equal(after.available, true)
    } finally {
        await server.close()
    }
})

test('permission denied returns off, denied, available even when Expo is unconfigured', async () => {
    const server = await serve()
    const host = unifiedHost({ permission: 'denied' })
    try {
        const { request } = await signedIn(server, host, {
            configured: false,
            readNativeStatus: async () => ({ available: false, permission: 'unavailable', reason: 'Push is not available on this development host.' }),
        })
        const denied = await request('enableUnifiedPush', {
            account: user.email,
            space: 'space-a',
            distributor: distributor.id,
        })
        assert.equal(denied.status, 'off')
        assert.equal(denied.permission, 'denied')
        assert.equal(denied.available, true)
        assert.equal(host.state.registers, 0)
        const expo = await request('notifications', { account: user.email, space: 'space-a' })
        assert.equal(expo.status, 'unconfigured')
    } finally {
        await server.close()
    }
})

test('no installed distributor is an empty list without a problem; a missing host has a problem', async () => {
    const server = await serve()
    try {
        const empty = unifiedHost({ distributors: [] })
        const { request } = await signedIn(server, empty)
        assert.deepEqual(await request('unifiedPushOptions', { account: user.email, space: 'space-a' }), {
            distributors: [],
        })
        const missing = createApiTransport({
            mode: 'device',
            store: memoryStore(),
            fetch: globalThis.fetch,
        })
        await missing('login', { address: server.origin, email: user.email, password })
        const unavailable = await missing('unifiedPushOptions', { account: user.email, space: 'space-a' })
        assert.deepEqual(unavailable.distributors, [])
        assert.equal(typeof unavailable.problem, 'string')
        assert.equal(unavailable.selected, undefined)
    } finally {
        await server.close()
    }
})

test('selected survives distributor uninstall and notifications stay on with a problem', async () => {
    const server = await serve()
    const host = unifiedHost()
    try {
        const { request } = await signedIn(server, host)
        await request('enableUnifiedPush', { account: user.email, space: 'space-a', distributor: distributor.id })
        host.state.distributors = []
        host.state.installed = false
        const options = await request('unifiedPushOptions', { account: user.email, space: 'space-a' })
        assert.equal(options.selected, distributor.id)
        assert.deepEqual(options.distributors, [])
        assert.match(options.problem, /no longer installed/)
        const notifications = await request('notifications', { account: user.email, space: 'space-a' })
        assert.equal(notifications.status, 'on')
        assert.match(notifications.problem, /no longer installed/)
    } finally {
        await server.close()
    }
})

test('rotation reports the new endpoint and sign-out clears UnifiedPush', async () => {
    const server = await serve()
    const host = unifiedHost()
    try {
        const { request } = await signedIn(server, host)
        await request('enableUnifiedPush', { account: user.email, space: 'space-a', distributor: distributor.id })
        host.state.endpoint = 'https://push.example.invalid/up/2'
        await request('rotateNotifications')
        assert.equal(server.devices.has('https://push.example.invalid/up/2'), true)
        await request('logout')
        assert.equal(host.state.selected, undefined)
        assert.equal(server.devices.size, 0)
    } finally {
        await server.close()
    }
})

test('a wake is authorized with the subscription header and a 403 shows nothing', async () => {
    const server = await serve()
    const host = unifiedHost()
    try {
        const { request } = await signedIn(server, host)
        await request('enableUnifiedPush', { account: user.email, space: 'space-a', distributor: distributor.id })
        const opened = await request('openNotification', {
            data: { kind: 'run.finished', thread: '33333333-3333-4333-8333-333333333333', user: user.userId },
        })
        assert.equal(opened.refreshInbox, true)
        const wake = server.seen.find((item) => item.path === '/api/push/wake')
        assert.equal(wake.headers['push-endpoint'], endpoint)
        assert.equal(JSON.stringify(opened).includes(endpoint), false)
    } finally {
        await server.close()
    }

    const refused = await serve({ wakeStatus: 403 })
    const refusedHost = unifiedHost()
    try {
        const { request } = await signedIn(refused, refusedHost)
        await request('enableUnifiedPush', { account: user.email, space: 'space-a', distributor: distributor.id })
        const opened = await request('openNotification', {
            data: { kind: 'run.finished', thread: '33333333-3333-4333-8333-333333333333', user: user.userId },
        })
        assert.equal(opened.refreshInbox, false)
    } finally {
        await refused.close()
    }
})
