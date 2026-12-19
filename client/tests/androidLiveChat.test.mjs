import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createAndroidEntryTransport, createAndroidStreamingFetch } from '../src/androidLiveEntry.ts'
import { originKey, refreshKey } from '../src/session.ts'
import { androidStorage, createAndroidHttpPort, liveAndroidTransport } from './helpers/androidLiveHarness.mjs'

const password = 'correct-horse-battery'
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [{ id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
}
const bot = {
    id: 'bot-1',
    name: 'Ada',
    handle: 'ada',
    status: 'ready',
    model: 'sample',
    parentBotId: null,
}
const thread = {
    id: 'thread-1',
    botId: 'bot-1',
    title: 'Notes',
    isShared: false,
    isMain: true,
    lastActivityAt: '2026-12-18T15:05:00.000Z',
    activeRunId: null,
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

function sendJson(res, status, value, { type = 'application/json', cookies = [] } = {}) {
    res.writeHead(status, {
        'content-type': type,
        'set-cookie': cookies,
    })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

function frame(seq, type, data, runId) {
    const stored = {
        seq,
        runId,
        type,
        data: JSON.stringify(data),
        createdAt: '2026-12-18T18:00:00.000Z',
    }
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(stored)}\n\n`
}

async function serveLiveChat() {
    let issued = 0
    let signedIn = false
    const seen = []
    const messages = [
        {
            id: 'message-1',
            threadId: 'thread-1',
            position: 1,
            role: 'user',
            parts: [{ kind: 'text', text: 'Hello' }],
            createdAt: '2026-12-18T15:04:00.000Z',
            authorUserId: 'user-1',
        },
    ]
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname + url.search, headers: req.headers, payload })
        if (url.pathname === '/api/antiforgery') {
            sendJson(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            assert.equal(req.headers['x-xsrf-token'], 'anti')
            assert.match(String(req.headers.cookie), /XSRF-TOKEN=anti/)
            if (payload.password !== password) {
                sendJson(res, 400, { title: 'Those details were not accepted.' }, { type: 'application/problem+json' })
                return
            }
            signedIn = true
            sendJson(res, 200, user, { cookies: ['Session=signed; Path=/'] })
            return
        }
        if (url.pathname === '/api/native/session') {
            issued += 1
            sendJson(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/native/refresh') {
            assert.equal(payload.refreshToken, `refresh-${issued}`)
            issued += 1
            sendJson(res, 200, { accessToken: `access-${issued}`, refreshToken: `refresh-${issued}`, expiresIn: 600 })
            return
        }
        if (url.pathname === '/api/session') {
            if (req.headers.authorization !== `Bearer access-${issued}`) {
                sendJson(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
                return
            }
            sendJson(res, 200, user)
            return
        }
        if (url.pathname === '/api/sign-out') {
            signedIn = false
            sendJson(res, 204, '')
            return
        }
        if (req.headers.authorization !== `Bearer access-${issued}`) {
            sendJson(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname === '/api/spaces/space-a/bots') {
            sendJson(res, 200, [bot])
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads') {
            sendJson(res, 200, [thread])
            return
        }
        if (url.pathname === '/api/spaces/space-a/bots/bot-1/main-thread' && req.method === 'PUT') {
            sendJson(res, 200, thread)
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1') {
            sendJson(res, 200, thread)
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            sendJson(res, 200, { hasEarlier: false, messages })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            const text = payload.text
            messages.push({
                id: 'message-2',
                threadId: 'thread-1',
                position: 2,
                role: 'user',
                parts: [{ kind: 'text', text }],
                createdAt: '2026-12-18T15:06:00.000Z',
                authorUserId: 'user-1',
            })
            sendJson(res, 200, {
                message: {
                    id: 'message-2',
                    role: 'user',
                    position: null,
                    parts: [{ kind: 'text', text }],
                    createdAt: '2026-12-18T15:06:00.000Z',
                    authorUserId: 'user-1',
                },
                run: { id: 'run-9', status: 'queued' },
            })
            return
        }
        if (url.pathname === '/api/spaces/space-a/runs/run-9/events') {
            res.writeHead(200, { 'content-type': 'text/event-stream' })
            res.write(frame(1, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'Hi' }, 'run-9'))
            res.write(frame(2, 'run.completed', { status: 'completed', reason: 'Done.' }, 'run-9'))
            res.end()
            return
        }
        if (url.pathname === '/api/spaces/space-a/runs/run-9') {
            sendJson(res, 200, { status: 'completed', lastEventSeq: 2 })
            return
        }
        sendJson(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, signedIn: () => signedIn }
}

test('live Android entry signs in, chats, streams, restores after a cold restart, and signs out', async () => {
    const server = await serveLiveChat()
    const storage = androidStorage()
    const native = createAndroidHttpPort({ chunkBytes: 9 })
    const request = liveAndroidTransport(storage, native)
    try {
        assert.equal(await request('address'), null)
        await assert.rejects(
            request('login', { address: server.origin, email: user.email, password: 'nope' }),
            (error) => error.status === 400 && !String(error.message).includes('nope'),
        )
        const person = await request('login', { address: server.origin, email: user.email, password })
        assert.equal(person.account, user.email)
        assert.equal(person.displayName, 'Ada')
        assert.equal(person.sessionOnly, false)
        assert.equal(await storage.get(refreshKey(server.origin)), 'refresh-1')
        assert.equal(await storage.get(originKey()), server.origin)
        assert.equal(JSON.stringify(person).includes(password), false)
        assert.equal(native.seen.some((call) => call.url.includes('sample.droverhand.local')), false)

        const bots = await request('bots', { account: person.account, space: 'space-a' })
        assert.equal(bots[0].id, 'bot-1')
        const opened = await request('open', { account: person.account, space: 'space-a', bot: 'bot-1' })
        assert.equal(opened.id, 'thread-1')
        const history = await request('history', { account: person.account, space: 'space-a', thread: 'thread-1' })
        assert.equal(history.messages[0].text, 'Hello')
        await request('saveDraft', {
            account: person.account,
            space: 'space-a',
            thread: 'thread-1',
            text: 'Sample draft',
        })
        assert.equal(
            await request('draft', { account: person.account, space: 'space-a', thread: 'thread-1' }),
            'Sample draft',
        )
        const sent = await request('send', {
            account: person.account,
            space: 'space-a',
            thread: 'thread-1',
            text: 'Need a live reply',
        })
        assert.equal(sent.run, 'run-9')
        const live = []
        const watched = await request(
            'watch',
            { account: person.account, space: 'space-a', thread: 'thread-1', run: 'run-9', subscription: 1 },
            (activity) => live.push(activity),
        )
        assert.equal(watched.status, 'completed')
        assert.equal(live.some((activity) => activity.text === 'Hi'), true)

        const restartedNative = createAndroidHttpPort({ chunkBytes: 9 })
        const restarted = liveAndroidTransport(storage, restartedNative)
        assert.equal(await restarted('address'), server.origin)
        const restored = await restarted('resume', { address: server.origin })
        assert.equal(restored.account, user.email)
        assert.equal(await storage.get(refreshKey(server.origin)), 'refresh-2')
        const inbox = await restarted('inbox', { account: restored.account, space: 'space-a' })
        assert.equal(inbox[0].id, 'thread-1')

        await restarted('logout')
        assert.equal(await storage.get(refreshKey(server.origin)), null)
        assert.equal(await storage.get(originKey()), null)
        const after = liveAndroidTransport(storage, createAndroidHttpPort())
        assert.equal(await after('address'), null)
        assert.equal(await after('resume', { address: server.origin }), null)
        await assert.rejects(after('bots', { account: user.email, space: 'space-a' }), /Sign in before continuing/)
        assert.equal(server.seen.some((call) => call.path === '/api/sign-out'), true)
        assert.equal(
            native.seen.every((call) => call.headers.cookie == null || !String(call.headers.cookie).includes('refresh-')),
            true,
        )
    } finally {
        await server.close()
    }
})

test('session-only Android storage signs in for this process and fails closed after a cold restart', async () => {
    const server = await serveLiveChat()
    const storage = androidStorage(true)
    const request = liveAndroidTransport(storage, createAndroidHttpPort())
    try {
        const person = await request('login', { address: server.origin, email: user.email, password })
        assert.equal(person.sessionOnly, true)
        assert.equal(storage.values.has(refreshKey(server.origin)), false)
        assert.equal(storage.values.has(originKey()), false)
        await request('saveDraft', {
            account: person.account,
            space: 'space-a',
            thread: 'thread-1',
            text: 'Sample session draft',
        })
        assert.equal(
            await request('draft', { account: person.account, space: 'space-a', thread: 'thread-1' }),
            'Sample session draft',
        )
        const restartedStorage = androidStorage(true)
        const restarted = liveAndroidTransport(restartedStorage, createAndroidHttpPort())
        assert.equal(await restarted('address'), null)
        assert.equal(await restarted('resume', { address: server.origin }), null)
    } finally {
        await server.close()
    }
})

test('live Android entry fails closed without the streaming adapter and never uses React Native fetch', async () => {
    const storage = androidStorage()
    assert.throws(
        () =>
            createAndroidEntryTransport({
                live: true,
                secureStorage: storage,
                pickFile: async () => null,
            }),
        /Live Android networking is unavailable/,
    )
    assert.throws(
        () =>
            createAndroidEntryTransport({
                live: true,
                secureStorage: storage,
                pickFile: async () => null,
                fetch: createAndroidStreamingFetch(createAndroidHttpPort()),
            }),
        /Live Android attachment HTTP is unavailable/,
    )
    assert.throws(() => createAndroidStreamingFetch({ open() {}, read() {} }), /Live Android networking is unavailable/)
    const request = liveAndroidTransport(storage, createAndroidHttpPort())
    await assert.rejects(request('login', { address: 'http://example.test', email: user.email, password }), /HTTPS/)
    await assert.rejects(request('bots', { account: user.email, space: 'space-a' }), /Choose a server first|Sign in/)
})

test('the Android storage port keeps one origin’s secrets and drops them on prefix clear', async () => {
    const storage = androidStorage()
    await storage.set('drover.native.refresh:https://one.test/', 'refresh-one')
    await storage.set('drover.local.v1:https://one.test/:user:space:thread:draft', 'draft-one')
    await storage.set('drover.native.refresh:https://two.test/', 'refresh-two')
    await storage.clearPrefix('drover.local.v1:https://one.test/:')
    assert.equal(await storage.get('drover.local.v1:https://one.test/:user:space:thread:draft'), null)
    assert.equal(await storage.get('drover.native.refresh:https://one.test/'), 'refresh-one')
    assert.equal(await storage.get('drover.native.refresh:https://two.test/'), 'refresh-two')
})
