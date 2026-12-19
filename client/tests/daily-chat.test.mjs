import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createApiTransport } from '../src/actions.ts'
import { createDroverClient } from '../src/api.ts'
import { createLocalStore, localKey } from '../src/localScope.ts'
import { memoryStore } from '../src/session.ts'

const password = 'correct-horse-battery'
const draftText = 'draft-secret-phrase'
const partsText = JSON.stringify({ files: [{ id: 'file-1', name: 'notes.txt', size: 4 }], quote: { id: 'message-1', text: 'parts-secret-phrase' } })
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: 'space-b', kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}
const otherUser = { ...user, userId: 'user-2', email: 'bea@example.com', displayName: 'Bea' }

const thread = {
    id: 'thread-1',
    botId: 'bot-1',
    title: 'Notes',
    isShared: false,
    isMain: true,
    lastActivityAt: '2026-12-18T15:05:00.000Z',
    activeRunId: 'run-4',
    attention: { waitingForYou: false, hasNew: true, failed: false },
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
    res.writeHead(status, { 'content-type': type, 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : value === undefined ? '' : JSON.stringify(value))
}

function signalFrame(kind, threadId) {
    return `event: ${kind}\ndata: ${JSON.stringify({ kind, threadId, runId: null, messageId: null })}\n\n`
}

function recordingStore() {
    const values = new Map()
    return {
        values,
        get: async (key) => (values.has(key) ? values.get(key) : null),
        set: async (key, value) => {
            values.set(key, value)
        },
        remove: async (key) => {
            values.delete(key)
        },
    }
}

test('startup themes stay on the device', async () => {
    let calls = 0
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: async () => {
            calls += 1
            throw new Error('network')
        },
    })
    const themes = await request('themes')
    assert.equal(calls, 0)
    assert.equal(themes[0].id, 'daybreak')
    assert.equal(themes[0].name, 'Daybreak')
    assert.equal(themes[0].variants[0].id, 'theme')
    assert.equal(themes[0].variants[0].dark.base, '#0B1022')
    assert.equal(themes[0].variants[0].dark.ink, '#F5F7FF')
    assert.equal(themes[0].variants[0].light.light, true)
    assert.equal(themes[0].variants[0].light.ink, '#0B1022')
    assert.equal(themes[0].variants[0].black.base, '#000000')
    assert.equal(themes[0].variants[0].black.panel, '#0B1022')
    assert.equal(themes[0].variants[0].black.card, '#10172C')
    assert.equal(themes[0].variants[0].black.light, false)
})

test('local drafts stay inside one origin, user, space, and thread', async () => {
    const store = recordingStore()
    const local = createLocalStore(store)
    const scope = { origin: 'http://127.0.0.1:9', userId: 'user-1', spaceId: 'space-a', threadId: 'thread-1' }
    const key = localKey(scope, 'draft')
    assert.equal(key.includes('user-1'), true)
    assert.equal(key.includes('space-a'), true)
    assert.equal(key.includes('thread-1'), true)
    await local.write(scope, 'draft', draftText)
    await local.write(scope, 'parts', partsText)
    assert.equal(await local.read(scope, 'draft'), draftText)
    assert.equal(await local.read({ ...scope, spaceId: 'space-b' }, 'draft'), null)
    assert.equal(await local.read({ ...scope, threadId: 'thread-2' }, 'draft'), null)
    assert.equal(await local.read({ ...scope, userId: 'user-2' }, 'draft'), null)
    assert.equal(await local.read({ ...scope, origin: 'http://127.0.0.1:8' }, 'draft'), null)
    await assert.rejects(() => local.write(scope, '../draft', 'nope'), /could not be read/)
    assert.equal([...store.values.values()].includes('nope'), false)
    const restarted = createLocalStore(store)
    assert.equal(await restarted.read(scope, 'parts'), partsText)
    await restarted.write(scope, 'draft', '')
    assert.equal(await restarted.read(scope, 'draft'), null)
    assert.equal(store.values.get(key), undefined)
    const otherKey = localKey({ ...scope, userId: 'user-2' }, 'draft')
    store.values.set(otherKey, 'other-secret')
    const index = `drover.local.v1:${encodeURIComponent(scope.origin)}:${encodeURIComponent(scope.userId)}:index`
    store.values.set(index, JSON.stringify([otherKey, localKey(scope, 'parts')]))
    await restarted.forget(scope.origin, scope.userId)
    assert.equal(store.values.get(otherKey), 'other-secret')
    assert.equal(store.values.get(localKey(scope, 'parts')), undefined)
    assert.equal(await restarted.read(scope, 'parts'), null)
})

test('a sign-out that overlaps a save does not keep the draft', async () => {
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    let waiting = false
    const values = new Map()
    const store = {
        get: async (key) => (values.has(key) ? values.get(key) : null),
        set: async (key, value) => {
            if (key.endsWith(':draft')) {
                waiting = true
                await gate
            }
            values.set(key, value)
        },
        remove: async (key) => {
            values.delete(key)
        },
    }
    const local = createLocalStore(store)
    const scope = { origin: 'http://127.0.0.1:9', userId: 'user-1', spaceId: 'space-a', threadId: 'thread-1' }
    const writing = local.write(scope, 'draft', draftText)
    while (!waiting) await new Promise((resolve) => setTimeout(resolve, 0))
    const forgotten = local.forget(scope.origin, scope.userId)
    release()
    await writing
    await forgotten
    assert.equal(await local.read(scope, 'draft'), null)
    assert.equal([...values.values()].includes(draftText), false)
})

test('authenticated daily chat uses v1 routes, scoped drafts, and signal reconnect', async () => {
    const seen = []
    let issued = 0
    let appearance
    let streams = 0
    let streamClosed = false
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/spaces/space-a/stream') {
            streams += 1
            assert.equal(req.headers['last-event-id'], undefined)
            assert.match(req.headers.authorization, /^Bearer access-/)
            res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' })
            if (streams === 1) {
                res.write(signalFrame('thread.changed', 'thread-1'))
                res.end()
                return
            }
            res.write(': keep-alive\n\n')
            res.write(signalFrame('thread.seen', 'thread-1'))
            const markClosed = () => {
                streamClosed = true
            }
            req.on('close', markClosed)
            res.on('close', markClosed)
            return
        }
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname + url.search, headers: req.headers, payload })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, undefined, { cookies: ['XSRF-TOKEN=anti; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            const signed = payload.email === otherUser.email ? otherUser : user
            send(res, 200, signed, { cookies: ['Session=signed; Path=/; Secure'] })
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
        if (!req.headers.authorization?.startsWith('Bearer access-')) {
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname === '/api/account/appearance' && req.method === 'GET') {
            if (!appearance) {
                send(res, 404, { title: 'Not Found' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, appearance)
            return
        }
        if (url.pathname === '/api/account/appearance' && req.method === 'PUT') {
            assert.deepEqual(Object.keys(payload).sort(), ['accent', 'liveness', 'mode', 'themeId'])
            appearance = payload
            send(res, 204, undefined)
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads' && req.method === 'GET') {
            send(res, 200, [thread])
            return
        }
        if (url.pathname === '/api/spaces/space-b/threads' && req.method === 'GET') {
            send(res, 200, [])
            return
        }
        if (url.pathname === '/api/spaces/space-a/bots/bot-1/main-thread' && req.method === 'PUT') {
            assert.equal(payload, undefined)
            send(res, 200, thread)
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1' && req.method === 'GET') {
            send(res, 200, thread)
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            send(res, 200, {
                hasEarlier: url.searchParams.has('before'),
                messages: [
                    {
                        id: 'message-1',
                        role: 'user',
                        position: 1,
                        parts: [{ kind: 'text', text: 'Hello' }],
                        createdAt: '2026-12-18T15:04:00.000Z',
                        authorUserId: 'user-1',
                    },
                ],
            })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/seen' && req.method === 'PUT') {
            assert.equal(payload, undefined)
            send(res, 204, undefined)
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            send(res, 200, {
                message: {
                    id: 'message-3',
                    role: 'user',
                    position: null,
                    parts: [{ kind: 'text', text: 'Hello' }],
                    createdAt: '2026-12-18T15:06:00.000Z',
                    authorUserId: 'user-1',
                },
                run: { id: 'run-9', status: 'queued' },
            })
            return
        }
        if (url.pathname === '/api/spaces/space-a/runs/run-9/cancel' && req.method === 'POST') {
            send(res, 200, { id: 'run-9', status: 'cancelled' })
            return
        }
        if (url.pathname === '/api/spaces/space-a/themes') {
            send(res, 200, [{ id: 'sample-dusk', name: 'Sample dusk', source: 'Sample extension', file: '{"id":"sample-dusk"}' }])
            return
        }
        if (url.pathname === '/api/spaces/space-a/bots') {
            send(res, 200, [])
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, undefined)
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = recordingStore()
    const request = createApiTransport({
        mode: 'device',
        store,
        sleep: async () => {},
    })
    const scope = { account: user.email, space: 'space-a' }
    try {
        const themes = await request('themes')
        assert.equal(themes[0].id, 'daybreak')
        assert.equal(seen.length, 0)
        const person = await request('login', { address: server.origin, email: user.email, password })
        assert.equal(await request('appearance', scope), null)
        const beforeBad = seen.length
        await assert.rejects(request('setAppearance', { ...scope, themeId: 'daybreak', mode: 'Blue', accent: 'theme', liveness: 'trail-ticker' }), /supported mode/)
        assert.equal(seen.length, beforeBad)
        const saved = await request('setAppearance', { ...scope, themeId: 'daybreak', mode: 'dark', accent: 'theme', liveness: 'trail-ticker' })
        assert.deepEqual(saved, { themeId: 'daybreak', mode: 'dark', accent: 'theme', liveness: 'trail-ticker' })
        assert.deepEqual(await request('appearance', scope), saved)
        const inbox = await request('inbox', scope)
        assert.equal(inbox[0].id, 'thread-1')
        assert.equal(inbox[0].activeRunId, 'run-4')
        assert.equal(inbox[0].attention.hasNew, true)
        assert.deepEqual(await request('inbox', { account: user.email, space: 'space-b' }), [])
        const opened = await request('open', { ...scope, bot: 'bot-1' })
        assert.equal(opened.isMain, true)
        assert.equal(opened.activeRunId, 'run-4')
        await request('saveDraft', { ...scope, thread: 'thread-1', text: draftText })
        await request('saveParts', { ...scope, thread: 'thread-1', text: partsText })
        assert.equal(await request('draft', { ...scope, thread: 'thread-1' }), draftText)
        assert.equal(await request('parts', { ...scope, thread: 'thread-1' }), partsText)
        assert.equal(await request('draft', { account: user.email, space: 'space-b', thread: 'thread-1' }), null)
        const draftKey = localKey({ origin: server.origin, userId: user.userId, spaceId: 'space-a', threadId: 'thread-1' }, 'draft')
        assert.equal(store.values.get(draftKey), draftText)
        const history = await request('history', { ...scope, thread: 'thread-1' })
        assert.equal(history.summary.activeRunId, 'run-4')
        assert.equal(history.summary.attention.hasNew, true)
        assert.equal(history.messages[0].text, 'Hello')
        const around = seen.length
        await assert.rejects(request('history', { ...scope, thread: 'thread-1', before: 'message-1', around: 'message-1' }), /one of before/)
        assert.equal(seen.length, around)
        await request('history', { ...scope, thread: 'thread-1', from: 'message-9' })
        assert.equal(seen.some((call) => call.path === '/api/spaces/space-a/threads/thread-1/messages/page?from=message-9'), true)
        assert.equal(seen.some((call) => call.path.includes('from=message-9') && call.path.includes('limit=')), false)
        await request('seen', { ...scope, thread: 'thread-1' })
        assert.equal(seen.some((call) => call.method === 'PUT' && call.path === '/api/spaces/space-a/threads/thread-1/seen'), true)
        const sent = await request('send', { ...scope, thread: 'thread-1', text: 'Hello' })
        assert.equal(sent.run, 'run-9')
        assert.equal(sent.message.pending, true)
        const stopped = await request('stop', { ...scope, run: 'run-9' })
        assert.equal(stopped.status, 'cancelled')
        const client = createDroverClient({ mode: 'device', store: memoryStore() })
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, 'space-a')
        const themesOnSpace = await client.listSpaceThemes()
        assert.equal(themesOnSpace[0].file, '{"id":"sample-dusk"}')
        const signals = []
        let second
        const sawSecond = new Promise((resolve) => {
            second = resolve
        })
        const watching = request('signals', { ...scope, subscription: 4 }, (signal) => {
            signals.push(signal)
            if (signal.kind === 'thread.seen') second()
        })
        await sawSecond
        assert.deepEqual(
            signals.map((signal) => signal.kind),
            ['thread.changed', 'reconnected', 'thread.seen'],
        )
        assert.equal(signals[0].threadId, 'thread-1')
        assert.equal(streams, 2)
        await request('unwatch', { subscription: 4 })
        assert.equal(await watching, undefined)
        for (let attempt = 0; attempt < 20 && !streamClosed; attempt += 1) {
            await new Promise((resolve) => setTimeout(resolve, 10))
        }
        assert.equal(streamClosed, true)
        const wire = JSON.stringify(seen.filter((call) => call.path !== '/api/sign-in'))
        assert.equal(wire.includes(password), false)
        assert.equal(wire.includes(draftText), false)
        assert.equal(wire.includes('parts-secret-phrase'), false)
        const resumed = createApiTransport({ mode: 'device', store })
        const again = await resumed('resume', { address: server.origin })
        assert.equal(again.account, user.email)
        assert.equal(await resumed('draft', { ...scope, thread: 'thread-1' }), draftText)
        await resumed('login', { address: server.origin, email: otherUser.email, password })
        assert.equal(await resumed('draft', { account: otherUser.email, space: 'space-a', thread: 'thread-1' }), null)
        assert.equal(store.values.get(draftKey), undefined)
    } finally {
        await server.close()
    }
})

test('a refused signal stream is not retried, and leaving the space ends it quietly', async () => {
    let streams = 0
    let opened
    const ready = new Promise((resolve) => {
        opened = resolve
    })
    let closed = false
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, undefined, { cookies: ['XSRF-TOKEN=anti; Path=/'] })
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
        if (url.pathname === '/api/spaces/space-a/stream' && streams === 0) {
            streams += 1
            send(res, 403, { title: 'That stream is not available.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname.endsWith('/stream')) {
            streams += 1
            res.writeHead(200, { 'content-type': 'text/event-stream' })
            res.write(': keep-alive\n\n')
            opened()
            req.on('close', () => {
                closed = true
            })
            return
        }
        if (url.pathname.endsWith('/bots')) {
            send(res, 200, [])
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        sleep: async () => assert.fail('retried a refusal'),
    })
    const scope = { account: user.email, space: 'space-a' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(request('signals', { ...scope, subscription: 1 }), (error) => error.status === 403)
        assert.equal(streams, 1)
        const watching = request('signals', { ...scope, subscription: 2 }).then(
            (value) => ({ aborted: false, value }),
            (error) => ({ aborted: true, error }),
        )
        await ready
        await request('bots', { account: user.email, space: 'space-b' })
        const stopped = await watching
        assert.equal(stopped.aborted, false)
        assert.equal(stopped.value, undefined)
        assert.equal(closed, true)
    } finally {
        await server.close()
    }
})
