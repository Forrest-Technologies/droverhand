import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createDroverClient } from '../src/api.ts'
import {
    createRunStatus,
    readSharedRunStatusNative,
    runStatusPhase,
    usableRunStatusNative,
} from '../src/runStatus.ts'
import { readRunStatusNative } from '../src/runStatusHost.ts'
import { memoryStore } from '../src/session.ts'

const runId = '33333333-3333-4333-8333-333333333333'
const otherRun = '44444444-4444-4444-8444-444444444444'
const botId = '55555555-5555-4555-8555-555555555555'
const secret = 'private-reply-text-must-not-cross'
const password = 'correct-horse-battery'
const token = `ExponentPushToken[${'a'.repeat(22)}]`
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: 'space-b', kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

function fakeSession(overrides = {}) {
    const listeners = new Set()
    const session = {
        origin: 'https://drover.example',
        person: { userId: 'user-1' },
        spaceId: 'space-a',
        generation: 1,
        onReset(listener) {
            listeners.add(listener)
            return () => listeners.delete(listener)
        },
        reset() {
            session.generation += 1
            for (const listener of [...listeners]) listener()
        },
        ...overrides,
    }
    return session
}

function fakeNative(overrides = {}) {
    const calls = []
    const native = {
        calls,
        async show(id, state) {
            calls.push({ method: 'show', args: [id, state] })
            if (overrides.show) await overrides.show(id, state)
        },
        async end(id) {
            calls.push({ method: 'end', args: [id] })
            if (overrides.end) await overrides.end(id)
        },
        async clear() {
            calls.push({ method: 'clear', args: [] })
            if (overrides.clear) await overrides.clear()
        },
    }
    return native
}

function methods(native) {
    return native.calls.map((call) => call.method)
}

async function waitFor(check) {
    for (let turn = 0; turn < 50; turn += 1) {
        if (check()) return
        await new Promise((resolve) => setImmediate(resolve))
    }
    assert.fail('timed out waiting for native run status')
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
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

function frame(seq, type, data, id = runId) {
    const stored = {
        seq,
        runId: id,
        type,
        data: JSON.stringify(data),
        createdAt: '2026-12-20T12:00:00.000Z',
    }
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(stored)}\n\n`
}

function pushHost() {
    return {
        configured: true,
        readToken: async () => token,
        requestPermission: async () => {},
        readNativeStatus: async () => ({ available: true, permission: 'granted', reason: '' }),
    }
}

async function serveClient(options = {}) {
    let issued = 0
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { cookies: ['XSRF-TOKEN=anti; Path=/'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user)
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
        if (url.pathname === '/api/push/expo' && req.method === 'PUT') {
            send(res, 204, '')
            return
        }
        if (url.pathname.startsWith('/api/push/expo/') && req.method === 'DELETE') {
            send(res, 204, '')
            return
        }
        if (req.method === 'GET' && url.pathname === `/api/spaces/space-a/runs/${runId}`) {
            send(res, 200, {
                id: runId,
                threadId: '66666666-6666-4666-8666-666666666666',
                botId,
                rootRunId: runId,
                status: 'running',
                attempt: 1,
                lastEventSeq: 1,
            })
            return
        }
        if (url.pathname === `/api/spaces/space-a/bots/${botId}/notify`) {
            if (req.method === 'PUT') {
                send(res, 200, { notifies: payload?.notifies === true })
                return
            }
            send(res, 200, { notifies: options.notifies !== false })
            return
        }
        if (options.route) {
            const handled = await options.route(req, res, url, payload)
            if (handled) return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return server
}

async function signedInClient(server, extras = {}) {
    const client = createDroverClient({
        mode: 'device',
        store: memoryStore(),
        push: pushHost(),
        ...extras,
    })
    await client.bindForAuth(server.origin)
    await client.signIn(user.email, password)
    client.useSpace(user.email, 'space-a')
    return client
}

test('only running and waiting are native phases', () => {
    assert.equal(runStatusPhase('running'), 'running')
    assert.equal(runStatusPhase('waiting'), 'waiting')
    assert.equal(runStatusPhase('queued'), null)
    assert.equal(runStatusPhase('completed'), null)
})

test('an incomplete native module is unavailable', () => {
    assert.equal(usableRunStatusNative(null), undefined)
    assert.equal(usableRunStatusNative({ show() {}, end() {} }), undefined)
    assert.equal(readRunStatusNative(), undefined)
    assert.equal(readSharedRunStatusNative(), undefined)
})

test('authorized running and waiting send only the run UUID and enum', async () => {
    const session = fakeSession()
    const native = fakeNative()
    const status = createRunStatus({
        session,
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'queued')
    await status.observe(runId, 'running')
    await status.observe(runId, 'running')
    await status.observe(runId, 'waiting')
    await status.finish(runId, 'completed')
    assert.deepEqual(native.calls, [
        { method: 'show', args: [runId, 'running'] },
        { method: 'show', args: [runId, 'waiting'] },
        { method: 'end', args: [runId] },
    ])
    assert.equal(JSON.stringify(native.calls).includes(secret), false)
})

test('a non-UUID run id never reaches the native module', async () => {
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe('run-1', 'running')
    await status.finish('run-1', 'completed')
    assert.deepEqual(native.calls, [])
})

test('notifications stay off until consent, then the held run can show', async () => {
    let consented = false
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => consented,
    })
    await status.observe(runId, 'running')
    assert.deepEqual(native.calls, [])
    consented = true
    await status.consentChanged()
    assert.deepEqual(methods(native), ['show'])
    consented = false
    await status.consentChanged()
    assert.deepEqual(methods(native), ['show', 'clear'])
})

test('sign-out and scope changes clear the native surface', async () => {
    const session = fakeSession()
    const native = fakeNative()
    const status = createRunStatus({
        session,
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'running')
    session.spaceId = null
    session.person = null
    session.reset()
    await status.idle()
    assert.deepEqual(methods(native), ['show', 'clear'])
})

test('a late show after a session reset is cleared and does not revive the old run', async () => {
    const session = fakeSession()
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const native = fakeNative({
        async show() {
            await held
        },
    })
    const status = createRunStatus({
        session,
        native: () => native,
        consented: async () => true,
    })
    const pending = status.observe(runId, 'running')
    await new Promise((resolve) => setImmediate(resolve))
    session.person = null
    session.spaceId = null
    session.reset()
    release()
    await pending
    await status.idle()
    await status.observe(runId, 'waiting')
    assert.equal(native.calls.some((call) => call.method === 'clear'), true)
    assert.equal(
        native.calls.filter((call) => call.method === 'show').length,
        1,
    )
})

test('terminal events end the run and ignore a later stale running update', async () => {
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'running')
    await status.observe(runId, 'completed')
    await status.observe(runId, 'running')
    await status.finish(runId, 'completed')
    assert.deepEqual(methods(native), ['show', 'end'])
    await status.attach(runId)
    await status.observe(runId, 'waiting')
    assert.deepEqual(methods(native), ['show', 'end', 'show'])
})

test('abort keeps the last shown phase and a missing module is a no-op', async () => {
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'waiting')
    await status.abort(runId)
    assert.deepEqual(methods(native), ['show'])

    const missing = createRunStatus({
        session: fakeSession(),
        native: () => undefined,
        consented: async () => true,
    })
    await missing.observe(runId, 'running')
    await missing.finish(runId, 'failed')
})

test('native errors stay inside the lifecycle', async () => {
    const native = fakeNative({
        async show() {
            throw new Error('native failed')
        },
    })
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'running')
    await status.finish(runId, 'cancelled')
    assert.deepEqual(methods(native), ['show'])
    assert.equal(native.calls[0].args[0], runId)
})

test('watching another run ends the previous UUID first', async () => {
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'running')
    await status.observe(otherRun, 'waiting')
    assert.deepEqual(native.calls, [
        { method: 'show', args: [runId, 'running'] },
        { method: 'end', args: [runId] },
        { method: 'show', args: [otherRun, 'waiting'] },
    ])
})

test('a refused watch ends a surface that had already been shown', async () => {
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'running')
    await status.fail(runId)
    assert.deepEqual(methods(native), ['show', 'end'])
})

test('the shared lookup accepts a complete injected DroverRunStatus module', () => {
    const native = fakeNative()
    const previous = globalThis.nativeModuleProxy
    globalThis.nativeModuleProxy = { DroverRunStatus: native }
    try {
        assert.equal(readSharedRunStatusNative(), native)
        assert.equal(readRunStatusNative(), native)
    } finally {
        if (previous === undefined) delete globalThis.nativeModuleProxy
        else globalThis.nativeModuleProxy = previous
    }

    const previousNative = globalThis.NativeModules
    globalThis.NativeModules = { DroverRunStatus: native }
    try {
        assert.equal(readSharedRunStatusNative(), native)
    } finally {
        if (previousNative === undefined) delete globalThis.NativeModules
        else globalThis.NativeModules = previousNative
    }
})

test('watching an authorized run reports native status only after notification consent', async () => {
    const native = fakeNative()
    const server = await serveClient({
        async route(req, res, url) {
            if (url.pathname === `/api/spaces/space-a/runs/${runId}/events`) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(frame(1, 'run.started', { status: 'running' }))
                res.write(frame(2, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: secret }))
                res.write(frame(3, 'run.waiting', { status: 'waiting', reason: 'awaiting_approval' }))
                res.write(frame(4, 'run.completed', { status: 'completed', reason: secret }))
                res.end()
                return true
            }
            return false
        },
    })
    try {
        const client = await signedInClient(server, { runStatus: native })
        const watched = new AbortController()
        await client.watchRun(runId, watched.signal, () => {})
        assert.deepEqual(
            native.calls.filter((call) => call.method !== 'clear'),
            [],
        )

        await client.enableNotifications()
        const again = new AbortController()
        await client.watchRun(runId, again.signal, () => {})
        assert.deepEqual(
            native.calls.filter((call) => call.method !== 'clear'),
            [
                { method: 'show', args: [runId, 'running'] },
                { method: 'show', args: [runId, 'waiting'] },
                { method: 'end', args: [runId] },
            ],
        )
        assert.equal(JSON.stringify(native.calls).includes(secret), false)
        assert.equal(JSON.stringify(native.calls).includes('awaiting_approval'), false)
    } finally {
        await server.close()
    }
})

test('turning notifications off, signing out, and changing space clear native run status', async () => {
    const native = fakeNative()
    let opened
    const ready = new Promise((resolve) => {
        opened = resolve
    })
    const server = await serveClient({
        async route(req, res, url) {
            if (url.pathname.endsWith(`/runs/${runId}/events`)) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(frame(1, 'run.started', { status: 'running' }))
                opened()
                return true
            }
            return false
        },
    })
    try {
        const client = await signedInClient(server, { runStatus: native })
        await client.enableNotifications()
        const watching = new AbortController()
        const pending = client.watchRun(runId, watching.signal, () => {})
        await ready
        await waitFor(() => native.calls.some((call) => call.method === 'show'))
        assert.deepEqual(native.calls.filter((call) => call.method === 'show'), [
            { method: 'show', args: [runId, 'running'] },
        ])

        await client.disableNotifications()
        assert.equal(native.calls.at(-1).method, 'clear')

        await client.enableNotifications()
        await waitFor(() => native.calls.filter((call) => call.method === 'show').length === 2)
        client.useSpace(user.email, 'space-b')
        watching.abort()
        await pending.catch(() => {})
        assert.equal(native.calls.at(-1).method, 'clear')
        await client.signOut()
        assert.equal(native.calls.at(-1).method, 'clear')
    } finally {
        await server.close()
    }
})

test('a muted bot never shows ongoing status, and unmuting can restore it', async () => {
    const native = fakeNative()
    let notifies = false
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
        botOf: async () => botId,
        notifies: async () => notifies,
    })
    await status.observe(runId, 'running')
    assert.deepEqual(native.calls, [])
    notifies = true
    await status.botNotifyChanged(botId, true)
    assert.deepEqual(native.calls, [{ method: 'show', args: [runId, 'running'] }])
    await status.botNotifyChanged(botId, false)
    assert.deepEqual(methods(native), ['show', 'clear'])
})

test('expiry ends the surface and a repeated phase does not revive it', async () => {
    const native = fakeNative()
    let expire
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
        lifetimeMs: 20,
        schedule(task) {
            expire = task
            return () => {
                expire = undefined
            }
        },
    })
    await status.observe(runId, 'running')
    expire()
    await status.idle()
    await status.observe(runId, 'running')
    assert.deepEqual(methods(native), ['show', 'end'])
    await status.observe(runId, 'waiting')
    assert.deepEqual(methods(native), ['show', 'end', 'show'])
})

test('a wake ends the ongoing surface without exposing payload content', async () => {
    const native = fakeNative()
    const status = createRunStatus({
        session: fakeSession(),
        native: () => native,
        consented: async () => true,
    })
    await status.observe(runId, 'waiting')
    await status.pushArrived()
    await status.observe(runId, 'waiting')
    assert.deepEqual(methods(native), ['show', 'end'])
    assert.equal(JSON.stringify(native.calls).includes(secret), false)
})

test('watching a muted bot never reports native status', async () => {
    const native = fakeNative()
    const server = await serveClient({
        notifies: false,
        async route(req, res, url) {
            if (url.pathname === `/api/spaces/space-a/runs/${runId}/events`) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(frame(1, 'run.started', { status: 'running' }))
                res.write(frame(2, 'run.completed', { status: 'completed', reason: secret }))
                res.end()
                return true
            }
            return false
        },
    })
    try {
        const client = await signedInClient(server, { runStatus: native })
        await client.enableNotifications()
        await client.watchRun(runId, new AbortController().signal, () => {})
        assert.deepEqual(
            native.calls.filter((call) => call.method === 'show'),
            [],
        )
        assert.equal(JSON.stringify(native.calls).includes(secret), false)
    } finally {
        await server.close()
    }
})

test('muting the watched bot clears an ongoing surface', async () => {
    const native = fakeNative()
    let opened
    const ready = new Promise((resolve) => {
        opened = resolve
    })
    const server = await serveClient({
        async route(req, res, url) {
            if (url.pathname.endsWith(`/runs/${runId}/events`)) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(frame(1, 'run.started', { status: 'running' }))
                opened()
                return true
            }
            return false
        },
    })
    try {
        const client = await signedInClient(server, { runStatus: native })
        await client.enableNotifications()
        const watching = new AbortController()
        const pending = client.watchRun(runId, watching.signal, () => {})
        await ready
        await waitFor(() => native.calls.some((call) => call.method === 'show'))
        await client.botNotify('setBotNotify', { bot: botId, notifies: false })
        assert.equal(native.calls.at(-1).method, 'clear')
        watching.abort()
        await pending.catch(() => {})
    } finally {
        await server.close()
    }
})

test('an unavailable native port leaves the authorized watch unchanged', async () => {
    const server = await serveClient({
        async route(req, res, url) {
            if (url.pathname === `/api/spaces/space-a/runs/${runId}/events`) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(frame(1, 'run.started', { status: 'running' }))
                res.write(frame(2, 'run.completed', { status: 'completed' }))
                res.end()
                return true
            }
            return false
        },
    })
    try {
        const client = await signedInClient(server, { runStatus: null })
        await client.enableNotifications()
        const end = await client.watchRun(runId, new AbortController().signal, () => {})
        assert.equal(end.status, 'completed')
    } finally {
        await server.close()
    }
})

test('an app with its own notifications asks their setting instead of a push registration', async () => {
    const native = fakeNative()
    let on = false
    let changed
    let finish
    const server = await serveClient({
        async route(req, res, url) {
            if (url.pathname === `/api/spaces/space-a/runs/${runId}/events`) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(frame(1, 'run.started', { status: 'running' }))
                finish = () => res.end(frame(2, 'run.completed', { status: 'completed' }))
                return true
            }
            return false
        },
    })
    try {
        const client = await signedInClient(server, {
            runStatus: native,
            push: undefined,
            ownAlerts: { on: () => on, changes: (listener) => { changed = listener } },
        })
        const seen = []
        const pending = client.watchRun(runId, new AbortController().signal, (activity) => seen.push(activity))
        await waitFor(() => seen.length > 0)
        assert.equal(methods(native).includes('show'), false)

        on = true
        changed()
        await waitFor(() => methods(native).includes('show'))
        on = false
        changed()
        await waitFor(() => methods(native).at(-1) === 'clear')
        on = true
        changed()
        await waitFor(() => methods(native).at(-1) === 'show')
        finish()
        await pending
        assert.deepEqual(native.calls.at(-1), { method: 'end', args: [runId] })
    } finally {
        await server.close()
    }
})

test('without push, inbox signals keep the status of a run whose chat was left true', async () => {
    const native = fakeNative()
    let signals
    const server = await serveClient({
        async route(req, res, url) {
            const events = url.pathname.match(/^\/api\/spaces\/space-a\/runs\/([^/]+)\/events$/)
            if (events) {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                // Like the server, a resumed stream sends only what is new.
                res.write(Number(req.headers['last-event-id']) ? ': open\n\n' : frame(1, 'run.started', { status: 'running' }, events[1]))
                return true
            }
            if (url.pathname === `/api/spaces/space-a/runs/${otherRun}`) {
                send(res, 200, { id: otherRun, botId, status: 'running', lastEventSeq: 1 })
                return true
            }
            if (url.pathname === '/api/spaces/space-a/stream') {
                res.writeHead(200, { 'content-type': 'text/event-stream' })
                res.write(': open\n\n')
                signals = res
                return true
            }
            return false
        },
    })
    const inbox = new AbortController()
    try {
        const client = await signedInClient(server, {
            runStatus: native,
            push: undefined,
            ownAlerts: { on: () => true, changes: () => {} },
        })
        let heard = 0
        const listening = client.watchSignals(inbox.signal, (signal) => { if (signal.runId) heard += 1 })
        listening.catch(() => {})
        const signal = async (kind, run) => {
            const count = heard
            signals.write(`data: ${JSON.stringify({ kind, threadId: '66666666-6666-4666-8666-666666666666', runId: run })}\n\n`)
            await waitFor(() => heard > count)
        }
        const watch = (run) => {
            const chat = new AbortController()
            const pending = client.watchRun(run, chat.signal, () => {})
            return async () => {
                chat.abort()
                await pending.catch(() => {})
            }
        }
        const last = (method, ...args) => waitFor(() => {
            const call = native.calls.at(-1)
            return call?.method === method && JSON.stringify(call.args) === JSON.stringify(args)
        })

        const leave = watch(runId)
        await last('show', runId, 'running')
        await waitFor(() => signals)
        // A watched run reports its own wait, so a late signal cannot bring back an old one.
        await signal('approval.waiting', runId)
        await leave()
        await last('show', runId, 'running')
        // The end of another run says nothing about this one.
        await signal('run.finished', otherRun)
        await signal('approval.waiting', runId)
        await last('show', runId, 'waiting')

        // The status follows the person to another run and back, and the end of the left one keeps it.
        const leaveOther = watch(otherRun)
        await last('show', otherRun, 'running')
        await leaveOther()
        const leaveAgain = watch(runId)
        await last('show', runId, 'running')
        await signal('run.finished', otherRun)
        await leaveAgain()
        await last('show', runId, 'running')
        await signal('run.finished', runId)
        await last('end', runId)
    } finally {
        inbox.abort()
        await server.close()
    }
})
