import assert from 'node:assert/strict'
import http from 'node:http'
import test from 'node:test'
import { createAppleCall } from '../src/appleCall.ts'
import { createAppleCallConnect } from '../src/appleCallSocket.ts'
import { createSession, memoryStore } from '../src/session.ts'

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

function pcm(bytes) {
    return Uint8Array.from(bytes)
}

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
        queued: [],
        faces: [],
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
        enqueue(pcmBase64) {
            state.queued.push(pcmBase64)
        },
        flush() {
            state.queued = []
        },
        closeSpeaker() {
            state.speakerOpen = false
            state.queued = []
            state.speakerCloses = (state.speakerCloses ?? 0) + 1
        },
        closeMicrophone() {
            state.microphoneOpen = false
            state.microphoneCloses = (state.microphoneCloses ?? 0) + 1
        },
        showStill() {
            state.faces.push('still')
        },
        showStalled() {
            state.faces.push('stalled')
        },
        showLive(jpegBase64) {
            if (!jpegBase64) return false
            state.faces.push('live')
            return true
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
        emit(event) {
            for (const listener of listeners) listener(event)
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
        openWait: null,
    }
    const native = {
        state,
        async open(request) {
            state.opens.push(request)
            if (state.openFails) throw new Error('nope')
            if (state.holdOpen) await new Promise((resolve) => {
                state.openWait = resolve
            })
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
    return native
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
        advance() {
            for (const item of ticks) item.tick(item.milliseconds)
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

async function serveCall({ probe = 426, title = 'Open a live call as a WebSocket.' } = {}) {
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
        if (url.pathname.endsWith('/call')) {
            send(res, probe, { title, status: probe }, { type: 'application/problem+json' })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    return { ...server, seen, issued: () => issued }
}

async function waitFor(predicate) {
    for (let i = 0; i < 50; i++) {
        if (predicate()) return
        await new Promise((resolve) => setTimeout(resolve, 10))
    }
    throw new Error('The call did not reach the expected state.')
}

async function signedIn(origin) {
    const session = createSession({ mode: 'device', store: memoryStore(), fetch: globalThis.fetch })
    session.bind(origin)
    await session.signIn(user.email, password)
    session.useSpace(user.email, 'space-a')
    return session
}

test('an Apple call probes with the session bearer and opens an authenticated socket', async () => {
    const server = await serveCall()
    const media = fakeNative()
    const sockets = fakeSocketNative()
    const clock = fakeClock()
    try {
        const session = await signedIn(server.origin)
        const call = await createAppleCall({
            session,
            threadId: 'thread-1',
            media,
            capabilities: { liveFace: true, policyAllowsAvatar: true },
            askVideo: true,
            fetch: globalThis.fetch,
            connect: createAppleCallConnect(sockets),
            clock,
        })
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        await call.start()
        await waitFor(() => media.state.microphoneOpen)
        const probe = server.seen.find((item) => item.path.endsWith('/call'))
        assert.equal(probe.headers.authorization, 'Bearer access-1')
        assert.equal(probe.headers.origin, undefined)
        assert.equal(sockets.state.opens.length, 1)
        assert.equal(sockets.state.opens[0].headers.Authorization, 'Bearer access-1')
        assert.equal(sockets.state.opens[0].headers.Origin, undefined)
        assert.match(sockets.state.opens[0].url, /avatar=1/)
        assert.match(sockets.state.opens[0].url, /video=narrow/)
        assert.equal(sockets.state.opens[0].url.includes('access-1'), false)
        assert.equal(call.view().authorization, 'upgrade')
        assert.equal(call.view().audio.playback, 'open')
        assert.equal(media.state.speakerOpen, true)
        assert.equal(media.state.microphoneOpen, true)
        assert.equal(JSON.stringify(call.view()).includes('access-1'), false)
        call.mute(true)
        media.emit({ type: 'capture', pcm: pcm([1, 0, 2, 0]) })
        assert.equal(sockets.state.sent.length, 0)
        call.close()
        call.close()
        assert.equal(media.state.speakerOpen, false)
        assert.equal(media.state.microphoneOpen, false)
        assert.ok(sockets.state.closed.length >= 1)
        assert.equal(clock.ticks.length, 0)
    } finally {
        await server.close()
    }
})

test('unknown live-face policy stays voice-only and never asks for a picture', async () => {
    const server = await serveCall()
    const sockets = fakeSocketNative()
    try {
        const session = await signedIn(server.origin)
        const call = await createAppleCall({
            session,
            threadId: 'thread-1',
            media: fakeNative(),
            capabilities: { liveFace: true },
            askVideo: true,
            fetch: globalThis.fetch,
            connect: createAppleCallConnect(sockets),
            clock: fakeClock(),
        })
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        await call.start()
        await waitFor(() => sockets.state.opens.length === 1)
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
        assert.match(sockets.state.opens[0].url, /vf=bin&va=1/)
        call.setVideo(true)
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_on')),
            false,
        )
        call.close()
    } finally {
        await server.close()
    }
})

test('reduced motion keeps the Apple call on the still face', async () => {
    const server = await serveCall()
    const sockets = fakeSocketNative()
    try {
        const session = await signedIn(server.origin)
        const call = await createAppleCall({
            session,
            threadId: 'thread-1',
            media: fakeNative({ reducedMotion: true }),
            capabilities: { liveFace: true, policyAllowsAvatar: true },
            askVideo: true,
            fetch: globalThis.fetch,
            connect: createAppleCallConnect(sockets),
            clock: fakeClock(),
        })
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        await call.start()
        await waitFor(() => sockets.state.opens.length === 1)
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
        assert.equal(call.view().face, 'still')
        call.close()
    } finally {
        await server.close()
    }
})

test('a refused probe never opens the Apple socket or the microphone', async () => {
    const server = await serveCall({ probe: 409, title: 'This bot cannot take a call right now.' })
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const session = await signedIn(server.origin)
        const call = await createAppleCall({
            session,
            threadId: 'thread-1',
            media,
            fetch: globalThis.fetch,
            connect: createAppleCallConnect(sockets),
            clock: fakeClock(),
        })
        await call.start()
        assert.equal(call.view().authorization, 'refused')
        assert.equal(call.view().problem, 'This bot cannot take a call right now.')
        assert.equal(sockets.state.opens.length, 0)
        assert.equal(media.state.microphoneOpen, false)
        assert.equal(media.state.speakerOpen, false)
        call.close()
    } finally {
        await server.close()
    }
})

test('changing space closes the Apple call and drops the bearer', async () => {
    const server = await serveCall()
    const media = fakeNative()
    const sockets = fakeSocketNative()
    try {
        const session = await signedIn(server.origin)
        const call = await createAppleCall({
            session,
            threadId: 'thread-1',
            media,
            fetch: globalThis.fetch,
            connect: createAppleCallConnect(sockets),
            clock: fakeClock(),
        })
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        await call.start()
        await waitFor(() => media.state.microphoneOpen)
        session.useSpace(user.email, 'space-b')
        assert.equal(media.state.microphoneOpen, false)
        assert.equal(media.state.speakerOpen, false)
        assert.ok(sockets.state.closed.length >= 1)
        call.close()
    } finally {
        await server.close()
    }
})

test('a missing Apple socket module fails closed and releases the ports', async () => {
    const server = await serveCall()
    const media = fakeNative()
    try {
        const session = await signedIn(server.origin)
        const call = await createAppleCall({
            session,
            threadId: 'thread-1',
            media,
            fetch: globalThis.fetch,
            connect: createAppleCallConnect(undefined),
            clock: fakeClock(),
        })
        await call.start()
        assert.equal(call.view().problem, 'The call could not be connected. Try again.')
        assert.equal(media.state.speakerOpen, false)
        assert.equal(media.state.microphoneOpen, false)
        call.close()
    } finally {
        await server.close()
    }
})

test('the Apple socket refuses a URL that leaves the signed-in call path', async () => {
    const connect = createAppleCallConnect(fakeSocketNative())
    const scope = {
        origin: 'https://drover.example',
        accountId: 'user-1',
        spaceId: 'space-a',
        threadId: 'thread-1',
        mode: 'device',
        head: 'apple',
        bearer: () => 'token',
        cookie: () => null,
        current: () => true,
    }
    await assert.rejects(
        () => connect('wss://other.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', scope),
        /could not be connected/,
    )
    await assert.rejects(
        () => connect('wss://drover.example/api/spaces/space-b/threads/thread-1/call?vf=bin&va=1', scope),
        /could not be connected/,
    )
})
