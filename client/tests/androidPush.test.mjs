import { createAndroidEntryTransport, createAndroidStreamingFetch } from '../src/androidLiveEntry.ts'
import { createAndroidAttachmentFetch } from '../src/androidAttachmentFetch.ts'
import {
    androidExpoProjectId,
    androidPushOptions,
    createAndroidExpoFetch,
    startAndroidPush,
} from '../src/androidPush.ts'
import { bindExpoNative, expoPushTokenUrl } from '../src/expoNative.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import http from 'node:http'

const root = resolve(import.meta.dirname, '..')
const projectId = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
const password = crypto.randomUUID()
const tokenOne = `ExponentPushToken[${crypto.randomUUID()}]`
const tokenTwo = `ExponentPushToken[${crypto.randomUUID()}]`
const fcmToken = `fcm-${crypto.randomUUID()}`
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

function memoryStorage() {
    const values = new Map()
    return {
        async status() {
            return { available: true, sessionOnly: false }
        },
        async get(key) {
            return values.get(key) ?? null
        },
        async set(key, value) {
            values.set(key, value)
        },
        async remove(key) {
            values.delete(key)
        },
        async clearPrefix(prefix) {
            for (const key of Array.from(values.keys())) {
                if (key.startsWith(prefix)) values.delete(key)
            }
        },
        values,
    }
}

function fcmPort(overrides = {}) {
    const state = {
        available: true,
        permission: 'undetermined',
        applicationId: 'com.forresttechnologies.drover.client.dev',
        deviceId: 'ABC-DEF',
        development: true,
        deviceToken: '',
        projectId,
        prompts: 0,
        registers: 0,
        pending: {},
        ...overrides,
    }
    return {
        state,
        get projectId() {
            return state.projectId
        },
        async status() {
            return { ...state }
        },
        async requestPermission() {
            state.prompts += 1
            if (overrides.deny) {
                state.permission = 'denied'
                return { permission: 'denied', granted: false }
            }
            state.permission = 'granted'
            return { permission: 'granted', granted: true }
        },
        async registerRemote() {
            state.registers += 1
            if (state.permission !== 'granted') throw new Error('native register refused')
            state.deviceToken = overrides.deviceToken ?? fcmToken
            return {
                type: overrides.type ?? 'android',
                deviceToken: state.deviceToken,
                applicationId: state.applicationId,
                deviceId: state.deviceId,
                development: state.development,
            }
        },
        async pendingWake() {
            return state.pending
        },
        async clearPendingWake() {
            state.pending = {}
        },
    }
}

function expoSend(token = tokenOne) {
    const seen = []
    return {
        seen,
        async send(url, init) {
            seen.push({ url, init })
            return {
                ok: true,
                status: 200,
                async json() {
                    return { data: { expoPushToken: token } }
                },
            }
        },
    }
}

function liveTransport(store, push, fetchImpl) {
    return createAndroidEntryTransport({
        live: true,
        secureStorage: store,
        pickFile: async () => null,
        fetch: fetchImpl ?? (async () => {
            throw new Error('this test uses the loopback server through the default fetch path')
        }),
        attachmentFetch: async () => {
            throw new Error('push tests do not upload a file')
        },
        push,
    })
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

async function servePush() {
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
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            registrations.set(payload.installationId, payload.token)
            send(res, 204, '')
            return
        }
        if (url.pathname.startsWith('/api/push/expo/') && req.method === 'DELETE') {
            registrations.delete(decodeURIComponent(url.pathname.slice('/api/push/expo/'.length)))
            send(res, 204, '')
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads') {
            send(res, 200, [thread])
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, registrations }
}

function assertNoSecret(value) {
    const text = typeof value === 'string' ? value : JSON.stringify(value)
    assert.equal(text.includes(tokenOne), false)
    assert.equal(text.includes(tokenTwo), false)
    assert.equal(text.includes(fcmToken), false)
    assert.equal(text.includes('ExponentPushToken'), false)
}

test('unconfigured Android push stays disabled and never prompts', async () => {
    const native = fcmPort({ projectId: '' })
    bindExpoNative(native, { projectId: androidExpoProjectId(native) })
    const push = androidPushOptions(native, expoSend().send)
    assert.equal(push.configured, false)
    await assert.rejects(() => push.requestPermission(), /not configured/)
    await assert.rejects(() => push.readToken(), /not configured/)
    assert.equal(native.state.prompts, 0)
    assert.equal(native.state.registers, 0)
    bindExpoNative(undefined)
})

test('status never asks for permission or reads an FCM token', async () => {
    const native = fcmPort()
    bindExpoNative(native, { projectId })
    const push = androidPushOptions(native, expoSend().send)
    const status = await push.readNativeStatus()
    assert.equal(status.available, true)
    assert.equal(status.permission, 'undetermined')
    assert.equal(native.state.prompts, 0)
    assert.equal(native.state.registers, 0)
    bindExpoNative(undefined)
})

test('FCM token port exchanges an Android token at the documented Expo endpoint', async () => {
    const native = fcmPort({ permission: 'granted' })
    bindExpoNative(native, { projectId })
    const expo = expoSend()
    const push = androidPushOptions(native, expo.send)
    const token = await push.readToken()
    assert.equal(token, tokenOne)
    assert.equal(native.state.registers, 1)
    assert.equal(native.state.prompts, 0)
    assert.equal(expo.seen.length, 1)
    assert.equal(expo.seen[0].url, expoPushTokenUrl)
    assert.deepEqual(JSON.parse(expo.seen[0].init.body), {
        type: 'fcm',
        deviceId: 'abc-def',
        development: true,
        appId: 'com.forresttechnologies.drover.client.dev',
        deviceToken: fcmToken,
        projectId,
    })
    bindExpoNative(undefined)
})

test('a non-Android device token is refused before Expo exchange', async () => {
    const native = fcmPort({ permission: 'granted', type: 'ios' })
    bindExpoNative(native, { projectId })
    const expo = expoSend()
    const push = androidPushOptions(native, expo.send)
    await assert.rejects(() => push.readToken(), /could not register/)
    assert.equal(expo.seen.length, 0)
    bindExpoNative(undefined)
})

test('Android Expo fetch uses the streaming port and refuses another host', async () => {
    const seen = []
    const payload = Buffer.from(JSON.stringify({ data: { expoPushToken: tokenOne } }))
    let reads = 0
    const sendHttp = createAndroidExpoFetch({
        async open(request) {
            seen.push(request)
            return {
                id: request.id,
                status: 200,
                headers: { 'Content-Type': 'application/json' },
                setCookies: [],
            }
        },
        async read() {
            reads += 1
            if (reads > 1) return { done: true }
            return { done: false, chunk: payload.toString('base64') }
        },
        async cancel() {},
    })
    const response = await sendHttp(expoPushTokenUrl, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: '{"type":"fcm"}',
    })
    assert.equal(response.ok, true)
    assert.deepEqual(await response.json(), { data: { expoPushToken: tokenOne } })
    assert.equal(seen[0].url, expoPushTokenUrl)
    assert.equal(seen[0].method, 'POST')
    await assert.rejects(
        () => sendHttp('https://evil.example/token', { method: 'POST', headers: {}, body: '{}' }),
        /could not register/,
    )
    assert.throws(() => createAndroidExpoFetch(undefined), /Live Android networking is unavailable/)
})

test('live entry enable asks for permission, then registers after consent', async () => {
    const server = await servePush()
    try {
        const native = fcmPort()
        bindExpoNative(native, { projectId })
        const expo = expoSend()
        const push = androidPushOptions(native, expo.send)
        const request = liveTransport(memoryStorage(), push, fetch)
        await request('login', { address: server.origin, email: user.email, password })
        const status = await request('notifications')
        assert.equal(status.status, 'off')
        assert.equal(native.state.prompts, 0)
        assert.equal(native.state.registers, 0)
        const enabled = await request('enableNotifications')
        assert.equal(enabled.status, 'on')
        assert.equal(native.state.prompts, 1)
        assert.equal(native.state.registers, 1)
        assertNoSecret(enabled)
        const put = server.seen.find((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(put.payload.token, tokenOne)
        bindExpoNative(undefined)
    } finally {
        await server.close()
    }
})

test('denied permission stays off and never reads an FCM token', async () => {
    const server = await servePush()
    try {
        const native = fcmPort({ deny: true })
        bindExpoNative(native, { projectId })
        const expo = expoSend()
        const request = liveTransport(memoryStorage(), androidPushOptions(native, expo.send), fetch)
        await request('login', { address: server.origin, email: user.email, password })
        const refused = await request('enableNotifications')
        assert.equal(refused.status, 'off')
        assert.match(refused.problem, /off for DroverHand/)
        assert.equal(native.state.prompts, 1)
        assert.equal(native.state.registers, 0)
        assert.equal(expo.seen.length, 0)
        assert.equal(server.registrations.size, 0)
        bindExpoNative(undefined)
    } finally {
        await server.close()
    }
})

test('unconfigured live builds fail closed without a permission prompt', async () => {
    const server = await servePush()
    try {
        const native = fcmPort({ projectId: '' })
        bindExpoNative(native, { projectId: '' })
        const request = liveTransport(memoryStorage(), androidPushOptions(native, expoSend().send), fetch)
        await request('login', { address: server.origin, email: user.email, password })
        const status = await request('notifications')
        assert.equal(status.status, 'unconfigured')
        const enabled = await request('enableNotifications')
        assert.equal(enabled.status, 'unconfigured')
        assert.equal(native.state.prompts, 0)
        assert.equal(native.state.registers, 0)
        assert.equal((await request('syncNotifications')).status, 'unconfigured')
        assert.equal((await request('rotateNotifications')).status, 'unconfigured')
        bindExpoNative(undefined)
    } finally {
        await server.close()
    }
})

test('rotation re-registers only after this account opted in', async () => {
    const server = await servePush()
    try {
        const native = fcmPort()
        bindExpoNative(native, { projectId })
        let current = tokenOne
        const expo = {
            seen: [],
            async send(url, init) {
                this.seen.push({ url, init })
                return {
                    ok: true,
                    status: 200,
                    async json() {
                        return { data: { expoPushToken: current } }
                    },
                }
            },
        }
        const request = liveTransport(memoryStorage(), androidPushOptions(native, expo.send.bind(expo)), fetch)
        await request('login', { address: server.origin, email: user.email, password })
        assert.equal((await request('rotateNotifications')).status, 'off')
        assert.equal(native.state.registers, 0)
        await request('enableNotifications')
        current = tokenTwo
        native.state.deviceToken = `${fcmToken}-rotated`
        const rotated = await request('rotateNotifications')
        assert.equal(rotated.status, 'on')
        assertNoSecret(rotated)
        const puts = server.seen.filter((item) => item.method === 'PUT' && item.path === '/api/push/expo')
        assert.equal(puts.at(-1).payload.token, tokenTwo)
        bindExpoNative(undefined)
    } finally {
        await server.close()
    }
})

test('generic wake routing refreshes the inbox and ignores untrusted targets', async () => {
    const server = await servePush()
    try {
        const native = fcmPort()
        bindExpoNative(native, { projectId })
        const request = liveTransport(memoryStorage(), androidPushOptions(native, expoSend().send), fetch)
        const opened = []
        const woke = Promise.withResolvers()
        const rotated = Promise.withResolvers()
        const stop = startAndroidPush(
            async (action, args) => {
                opened.push({ action, args })
                const result = await request(action, args)
                if (action === 'openNotification') woke.resolve(result)
                if (action === 'rotateNotifications') rotated.resolve(result)
                return result
            },
            native,
            {
                addListener(event, handler) {
                    native.state[`on:${event}`] = handler
                    return { remove() { delete native.state[`on:${event}`] } }
                },
            },
        )
        await request('login', { address: server.origin, email: user.email, password })
        native.state['on:droverPushWake']({
            kind: 'wake',
            url: 'https://evil.example/phish',
            thread: 'thread-1',
            target: '/spaces/other',
        })
        const wake = await woke.promise
        assert.equal(opened[0].action, 'openNotification')
        assert.equal(opened[0].args.data.url, 'https://evil.example/phish')
        assert.equal(wake.refreshInbox, true)
        assert.equal('url' in wake, false)
        const result = await request('openNotification', {
            account: user.email,
            space: 'space-a',
            data: { kind: 'wake', url: 'https://evil.example/phish', thread: 'thread-1' },
        })
        assert.equal(result.refreshInbox, true)
        assert.equal(result.threads[0].id, 'thread-1')
        assert.equal('url' in result, false)
        native.state['on:droverPushRotated']({})
        await rotated.promise
        assert.equal(opened.some((item) => item.action === 'rotateNotifications'), true)
        stop()
        bindExpoNative(undefined)
    } finally {
        await server.close()
    }
})

test('sample entry stays on the labeled fixture and does not start push', async () => {
    const transport = createAndroidEntryTransport({
        live: false,
        secureStorage: memoryStorage(),
        pickFile: async () => null,
        push: androidPushOptions(fcmPort(), expoSend().send),
    })
    assert.equal(await transport('address'), 'https://sample.droverhand.local')
    const entry = readFileSync(resolve(root, 'index.android.js'), 'utf8')
    assert.match(entry, /if \(live\) \{\n    bindExpoNative/)
    assert.match(entry, /push: live \? androidPushOptions/)
    assert.match(entry, /if \(live\) \{\n    startAndroidPush/)
    assert.doesNotMatch(entry, /enableNotifications/)
    assert.doesNotMatch(entry, /requestExpoNativePermission/)
    const release = readFileSync(resolve(root, 'android/app/build.gradle.kts'), 'utf8')
    assert.match(release, /buildConfigField\("boolean", "LIVE_TRANSPORT", "true"\)/)
    assert.match(release, /FIXTURE_TRANSPORT_ENABLED", "false"/)
})

test('live entry fails closed when Expo exchange HTTP is missing', () => {
    assert.throws(() => createAndroidExpoFetch(undefined), /Live Android networking is unavailable/)
    assert.throws(
        () =>
            createAndroidEntryTransport({
                live: true,
                secureStorage: memoryStorage(),
                pickFile: async () => null,
                fetch: createAndroidStreamingFetch(undefined),
                attachmentFetch: createAndroidAttachmentFetch(undefined),
            }),
        /Live Android networking is unavailable/,
    )
})

test('errors never include the FCM or Expo token', async () => {
    const native = fcmPort({ permission: 'granted', deviceToken: fcmToken })
    bindExpoNative(native, { projectId })
    const push = androidPushOptions(native, async () => ({
        ok: false,
        status: 500,
        async json() {
            return { error: tokenOne }
        },
    }))
    await assert.rejects(() => push.readToken(), (error) => {
        assertNoSecret(error.message)
        return error.message === 'Expo did not issue a notification token.'
    })
    bindExpoNative(undefined)
})
