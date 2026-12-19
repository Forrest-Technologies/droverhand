import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createAppleCallHost } from '../src/appleCallRuntime.ts'
import { createAppleCallConnect } from '../src/appleCallSocket.ts'
import { callActions } from '../src/callHandlers.ts'
import { memoryStore } from '../src/session.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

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
const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }

function fakeNative(initial = {}) {
    const listeners = new Set()
    const state = {
        availability: 'ok',
        cancelsEcho: true,
        reducedMotion: false,
        narrow: true,
        playedMs: 0,
        speakerOpen: false,
        microphoneOpen: false,
        requests: 0,
        ...initial,
    }
    return {
        state,
        snapshot() {
            return {
                availability: state.availability,
                cancelsEcho: state.cancelsEcho,
                reducedMotion: state.reducedMotion,
                narrow: state.narrow,
                playedMs: state.playedMs,
                speakerOpen: state.speakerOpen,
                microphoneOpen: state.microphoneOpen,
            }
        },
        playedMs() {
            return state.playedMs
        },
        enqueue() {},
        flush() {},
        closeSpeaker() {
            state.speakerOpen = false
        },
        closeMicrophone() {
            state.microphoneOpen = false
        },
        showStill() {},
        showStalled() {},
        showLive() {
            return initial.showLive !== false
        },
        async requestMicrophone() {
            state.requests += 1
            return state.availability
        },
        async openSpeaker() {
            state.speakerOpen = true
        },
        async openMicrophone() {
            if (state.availability !== 'ok') return state.availability
            state.microphoneOpen = true
            return 'ok'
        },
        subscribe(listener) {
            listeners.add(listener)
            return () => listeners.delete(listener)
        },
    }
}

function fakeSocketNative() {
    const state = {
        opens: [],
        sent: [],
        closed: [],
        inbox: [],
        waiters: [],
    }
    return {
        state,
        async open(request) {
            state.opens.push(request)
            return { id: request.id }
        },
        async send(request) {
            state.sent.push(request)
        },
        receive() {
            if (state.inbox.length) return Promise.resolve(state.inbox.shift())
            if (state.ended) return Promise.resolve({ done: true })
            return new Promise((resolve) => state.waiters.push(resolve))
        },
        async close(id) {
            state.closed.push(id)
            state.ended = true
            for (const waiter of state.waiters.splice(0)) waiter({ done: true })
        },
        push(message) {
            const waiter = state.waiters.shift()
            if (waiter) waiter(message)
            else state.inbox.push(message)
        },
    }
}

function fakeClock() {
    const ticks = []
    return {
        ticks,
        every(milliseconds, tick) {
            ticks.push({ milliseconds, tick })
            return () => {
                ticks.length = 0
            }
        },
    }
}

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

async function serveCall({
    probe = 426,
    title = 'Open a live call as a WebSocket.',
    capabilities,
} = {}) {
    let issued = 0
    const seen = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({ method: req.method, path: url.pathname, search: url.search, headers: req.headers, payload })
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
        if (url.pathname.endsWith('/call/capabilities')) {
            if (typeof capabilities?.hold === 'function') await capabilities.hold()
            if (capabilities?.hang) {
                await new Promise(() => {})
                return
            }
            const status = capabilities?.status ?? (capabilities ? 200 : 404)
            if (status !== 200) {
                send(res, status, { title: 'Missing.' }, { type: 'application/problem+json' })
                return
            }
            const value = Object.hasOwn(capabilities ?? {}, 'raw')
                ? capabilities.raw
                : (capabilities?.body ?? { videoAvailable: capabilities?.videoAvailable === true })
            send(res, 200, value, { type: capabilities?.type ?? 'application/json' })
            return
        }
        if (url.pathname.endsWith('/call')) {
            send(res, probe, { title, status: probe }, { type: 'application/problem+json' })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen }
}

async function waitFor(predicate) {
    for (let i = 0; i < 50; i++) {
        if (predicate()) return
        await new Promise((resolve) => setTimeout(resolve, 10))
    }
    throw new Error('The call did not reach the expected state.')
}

async function signedTransport(origin, host) {
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        fetch: globalThis.fetch,
        call: host,
    })
    await request('login', { address: origin, email: user.email, password })
    return request
}

function appleHost(media, sockets, extras = {}) {
    return createAppleCallHost({
        media,
        fetch: globalThis.fetch,
        connect: createAppleCallConnect(sockets),
        clock: fakeClock(),
        ...extras,
    })
}

test('call actions are registered on the shared transport', () => {
    for (const action of callActions) assert.equal(implementedActions.includes(action), true)
})

test('a host without Apple call ports reports unavailable and never prompts', async () => {
    const server = await serveCall()
    try {
        const request = await signedTransport(server.origin)
        const status = await request('callStatus', scope)
        assert.deepEqual(status, { available: false, videoAvailable: false, view: null })
        const started = await request('startCall', { ...scope, video: true })
        assert.deepEqual(started, { available: false, videoAvailable: false, view: null })
        const muted = await request('muteCall', { ...scope, muted: true })
        assert.equal(muted.available, false)
        const ended = await request('endCall', scope)
        assert.equal(ended.view, null)
        assert.equal(server.seen.some((item) => item.path.endsWith('/call')), false)
    } finally {
        await server.close()
    }
})

test('callStatus does not start a call or ask for the microphone', async () => {
    const server = await serveCall()
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        const status = await request('callStatus', scope)
        assert.equal(status.available, true)
        assert.equal(status.videoAvailable, false)
        assert.equal(status.view, null)
        assert.equal(media.state.requests, 0)
        assert.equal(sockets.state.opens.length, 0)
        assert.equal(server.seen.some((item) => item.path.endsWith('/call')), false)
    } finally {
        await server.close()
    }
})

test('startCall is the only prompt, stays voice-only, and returns the polled view', async () => {
    const server = await serveCall()
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => media.state.microphoneOpen)
        assert.equal(media.state.requests, 1)
        assert.equal(started.available, true)
        assert.equal(started.videoAvailable, false)
        assert.equal(started.view.authorization, 'upgrade')
        assert.equal(started.view.audio.playback, 'open')
        assert.equal(Array.isArray(started.view.outbound) && started.view.outbound.length === 0, true)
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
        assert.match(sockets.state.opens[0].url, /vf=bin&va=1/)
        const muted = await request('muteCall', { ...scope, muted: true })
        assert.equal(muted.view.audio.muted, true)
        const video = await request('videoCall', { ...scope, on: true })
        assert.equal(video.videoAvailable, false)
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_on')),
            false,
        )
        const polled = await request('callStatus', scope)
        assert.equal(polled.view.audio.muted, true)
        const ended = await request('endCall', scope)
        assert.equal(ended.view, null)
        assert.equal(media.state.microphoneOpen, false)
        assert.equal(media.state.speakerOpen, false)
    } finally {
        await server.close()
    }
})

test('call actions stay on the requested thread and space', async () => {
    const server = await serveCall()
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        await request('startCall', { ...scope, video: false })
        await waitFor(() => media.state.microphoneOpen)
        const other = await request('callStatus', { ...scope, thread: 'thread-2' })
        assert.equal(other.view, null)
        const ignored = await request('muteCall', { ...scope, thread: 'thread-2', muted: true })
        assert.equal(ignored.view, null)
        const current = await request('callStatus', scope)
        assert.equal(current.view.audio.muted, false)
        await request('callStatus', { account: user.email, space: 'space-b', thread: 'thread-1' })
        assert.equal(media.state.microphoneOpen, false)
        const after = await request('callStatus', { account: user.email, space: 'space-b', thread: 'thread-1' })
        assert.equal(after.available, true)
        assert.equal(after.view, null)
    } finally {
        await server.close()
    }
})

test('a missing Apple media module stays unavailable', async () => {
    const server = await serveCall()
    const media = fakeNative()
    try {
        const request = await signedTransport(
            server.origin,
            appleHost(media, fakeSocketNative(), { available: false }),
        )
        const status = await request('callStatus', scope)
        assert.deepEqual(status, { available: false, videoAvailable: false, view: null })
        await request('startCall', { ...scope, video: false })
        assert.equal(media.state.requests, 0)
    } finally {
        await server.close()
    }
})

test('call actions need a conversation, an account, and a space', async () => {
    const request = createApiTransport({ mode: 'device', store: memoryStore() })
    await assert.rejects(() => request('callStatus', { thread: 'thread-1' }), /account and a space/)
    const server = await serveCall()
    try {
        const signed = await signedTransport(server.origin)
        await assert.rejects(() => signed('callStatus', { account: user.email, space: 'space-a' }), /conversation/)
        await assert.rejects(
            () => signed('muteCall', { ...scope, muted: 'yes' }),
            /muted/,
        )
    } finally {
        await server.close()
    }
})

test('LiveAvatar.apple.tsx mounts the native avatar view', () => {
    const source = readFileSync(resolve(import.meta.dirname, '../src/LiveAvatar.apple.tsx'), 'utf8')
    assert.match(source, /export function LiveAvatar/)
    assert.match(source, /requireNativeComponent/)
    assert.match(source, /DroverAvatarView/)
    assert.match(source, /StyleProp<ViewStyle>/)
})

test('hanging up during microphone permission prevents a late call', () => checkCancelledStart(false))
test('switching spaces during microphone permission prevents a late call', () => checkCancelledStart(true))

async function checkCancelledStart(switchSpace) {
    const server = await serveCall({ probe: 403 })
    const media = fakeNative()
    const sockets = fakeSocketNative()
    const permission = Promise.withResolvers()
    media.requestMicrophone = () => {
        media.state.requests++
        return permission.promise
    }
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        const pending = request('startCall', scope)
        await waitFor(() => media.state.requests === 1)
        await assert.rejects(request('startCall', scope), /already starting/)
        const current = switchSpace ? { ...scope, space: 'space-b' } : scope
        await request(switchSpace ? 'callStatus' : 'endCall', current)
        permission.resolve('ok')
        await assert.rejects(pending, /session changed|cancelled/)
        assert.equal(server.seen.some(item => item.path.endsWith('/call')), false)
        assert.equal(sockets.state.opens.length, 0)
        assert.equal((await request('callStatus', current)).view, null)
    } finally {
        permission.resolve('ok')
        await server.close()
    }
}

test('callStatus never fetches capabilities', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const media = fakeNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, fakeSocketNative()))
        const status = await request('callStatus', scope)
        assert.equal(status.available, true)
        assert.equal(status.videoAvailable, false)
        assert.equal(media.state.requests, 0)
        assert.equal(
            server.seen.some((item) => item.path.endsWith('/call/capabilities')),
            false,
        )
    } finally {
        await server.close()
    }
})

test('startCall reads capabilities once and offers video only for a literal true', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: false })
        await waitFor(() => media.state.microphoneOpen)
        assert.equal(started.videoAvailable, true)
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
        const capabilities = server.seen.filter((item) => item.path.endsWith('/call/capabilities'))
        assert.equal(capabilities.length, 1)
        assert.equal(capabilities[0].method, 'GET')
        assert.equal(capabilities[0].path, '/api/spaces/space-a/threads/thread-1/call/capabilities')
        assert.equal(capabilities[0].search, '')
        assert.equal(capabilities[0].headers.authorization, 'Bearer access-1')
        assert.equal(capabilities[0].headers.origin, undefined)
        assert.equal(JSON.stringify(started).includes('access-1'), false)
        const video = await request('videoCall', { ...scope, on: true })
        assert.equal(video.videoAvailable, true)
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_on')),
            true,
        )
        const off = await request('videoCall', { ...scope, on: false })
        assert.equal(off.videoAvailable, true)
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_off')),
            true,
        )
        await request('callStatus', scope)
        await request('callStatus', scope)
        assert.equal(server.seen.filter((item) => item.path.endsWith('/call/capabilities')).length, 1)
        assert.equal(JSON.stringify(await request('callStatus', scope)).includes('access-1'), false)
    } finally {
        await server.close()
    }
})

test('an explicit video start asks for a face when capabilities authorize one', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(fakeNative(), sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => sockets.state.opens.length === 1)
        assert.equal(started.videoAvailable, true)
        assert.match(sockets.state.opens[0].url, /avatar=1/)
        assert.equal(sockets.state.opens[0].url.includes('access-1'), false)
    } finally {
        await server.close()
    }
})

test('reduced motion keeps a granted face on the still picture', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(
            server.origin,
            appleHost(fakeNative({ reducedMotion: true }), sockets),
        )
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => sockets.state.opens.length === 1)
        assert.equal(started.videoAvailable, true)
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
        assert.equal(started.view.face, 'still')
        await request('videoCall', { ...scope, on: true })
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_on')),
            false,
        )
    } finally {
        await server.close()
    }
})

test('unknown, refused, and malformed capabilities keep audio and withhold video', async () => {
    const cases = [
        { name: 'missing', capabilities: undefined },
        { name: 'forbidden', capabilities: { status: 403 } },
        { name: 'unsupported', capabilities: { status: 405 } },
        { name: 'false', capabilities: { videoAvailable: false } },
        { name: 'string true', capabilities: { body: { videoAvailable: 'true' } } },
        { name: 'number', capabilities: { body: { videoAvailable: 1 } } },
        { name: 'malformed', capabilities: { raw: '{', type: 'application/json' } },
        { name: 'array', capabilities: { body: [{ videoAvailable: true }] } },
    ]
    for (const item of cases) {
        const server = await serveCall({ capabilities: item.capabilities })
        const media = fakeNative()
        const sockets = fakeSocketNative()
        try {
            const request = await signedTransport(server.origin, appleHost(media, sockets))
            sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
            const started = await request('startCall', { ...scope, video: true })
            await waitFor(() => media.state.microphoneOpen)
            assert.equal(started.available, true, item.name)
            assert.equal(started.videoAvailable, false, item.name)
            assert.equal(started.view.authorization, 'upgrade', item.name)
            assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false, item.name)
            await request('videoCall', { ...scope, on: true })
            assert.equal(
                sockets.state.sent.some((entry) => entry.text?.includes('video_on')),
                false,
                item.name,
            )
        } finally {
            await server.close()
        }
    }
})

test('a capabilities timeout still starts audio without granting video', async () => {
    const server = await serveCall({ capabilities: { hang: true } })
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(
            server.origin,
            appleHost(media, sockets, { capabilitiesTimeoutMs: 40 }),
        )
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => media.state.microphoneOpen)
        assert.equal(started.videoAvailable, false)
        assert.equal(started.view.authorization, 'upgrade')
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
    } finally {
        await server.close()
    }
})

test('hanging up during the capabilities read prevents a late call', async () => {
    const held = Promise.withResolvers()
    const server = await serveCall({
        capabilities: {
            videoAvailable: true,
            hold: () => held.promise,
        },
    })
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        const pending = request('startCall', { ...scope, video: true })
        await waitFor(() => server.seen.some((item) => item.path.endsWith('/call/capabilities')))
        await request('endCall', scope)
        held.resolve()
        await assert.rejects(pending, /session changed|cancelled/)
        assert.equal(media.state.requests, 0)
        assert.equal(server.seen.some((item) => item.path.endsWith('/call')), false)
        assert.equal(sockets.state.opens.length, 0)
        assert.equal((await request('callStatus', scope)).view, null)
    } finally {
        held.resolve()
        await server.close()
    }
})

test('switching spaces during the capabilities read prevents a late call', async () => {
    const held = Promise.withResolvers()
    const server = await serveCall({
        capabilities: {
            videoAvailable: true,
            hold: () => held.promise,
        },
    })
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        const pending = request('startCall', { ...scope, video: true })
        await waitFor(() => server.seen.some((item) => item.path.endsWith('/call/capabilities')))
        await request('callStatus', { ...scope, space: 'space-b' })
        held.resolve()
        await assert.rejects(pending, /session changed|cancelled/)
        assert.equal(media.state.requests, 0)
        assert.equal(sockets.state.opens.length, 0)
        const after = await request('callStatus', { ...scope, space: 'space-b' })
        assert.equal(after.view, null)
        assert.equal(after.videoAvailable, false)
    } finally {
        held.resolve()
        await server.close()
    }
})

test('a rejected avatar picture keeps the still face and the voice', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const media = fakeNative({ showLive: false })
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(media, sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => media.state.microphoneOpen)
        assert.equal(started.videoAvailable, true)
        assert.equal(started.view.audio.playback, 'open')
        assert.equal(media.state.speakerOpen, true)
        assert.equal(started.view.face, 'still')
    } finally {
        await server.close()
    }
})

test('a retry after hangup reads capabilities again', async () => {
    let videoAvailable = true
    const server = await serveCall({
        capabilities: {
            get videoAvailable() {
                return videoAvailable
            },
        },
    })
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, appleHost(fakeNative(), sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const first = await request('startCall', { ...scope, video: false })
        assert.equal(first.videoAvailable, true)
        await request('endCall', scope)
        videoAvailable = false
        sockets.state.ended = false
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const second = await request('startCall', { ...scope, video: true })
        assert.equal(second.videoAvailable, false)
        assert.equal(server.seen.filter((item) => item.path.endsWith('/call/capabilities')).length, 2)
        await waitFor(() => sockets.state.opens.length === 2)
        assert.equal(sockets.state.opens[1].url.includes('avatar=1'), false)
    } finally {
        await server.close()
    }
})
