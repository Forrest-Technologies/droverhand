import assert from 'node:assert/strict'
import http from 'node:http'
import test from 'node:test'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { androidCallVoice, createAndroidCall, createAndroidCallFetch } from '../src/androidCall.ts'
import { createAndroidCallHost } from '../src/androidCallRuntime.ts'
import { createAndroidCallConnect } from '../src/androidCallSocket.ts'
import { bytesToBase64 } from '../src/androidLiveEntry.ts'
import { callSocketUrl } from '../src/call/probe.ts'
import { callActions } from '../src/callHandlers.ts'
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
const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }

function fakeEmitter() {
    const listeners = new Map()
    return {
        addListener(event, listener) {
            let group = listeners.get(event)
            if (!group) {
                group = new Set()
                listeners.set(event, group)
            }
            group.add(listener)
            return {
                remove() {
                    group.delete(listener)
                },
            }
        },
        emit(event, payload) {
            for (const listener of listeners.get(event) ?? []) listener(payload)
        },
    }
}

function fakeAndroidVoice(initial = {}) {
    const emitter = fakeEmitter()
    const state = {
        availability: 'ok',
        cancelsEcho: true,
        reducedMotion: false,
        narrow: true,
        playedMs: 0,
        speakerOpen: false,
        microphoneOpen: false,
        requests: 0,
        queued: [],
        flushes: 0,
        speakerCloses: 0,
        microphoneCloses: 0,
        ...initial,
    }
    const module = {
        async snapshot() {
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
        enqueue(pcmBase64) {
            state.queued.push(pcmBase64)
        },
        flush() {
            state.flushes += 1
            state.queued = []
        },
        closeSpeaker() {
            state.speakerOpen = false
            state.queued = []
            state.speakerCloses += 1
        },
        closeMicrophone() {
            state.microphoneOpen = false
            state.microphoneCloses += 1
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
        showStill() {
            state.faces = [...(state.faces ?? []), 'still']
        },
        showStalled() {
            state.faces = [...(state.faces ?? []), 'stalled']
        },
        showLive(jpegBase64) {
            if (!jpegBase64 || state.decodeOk === false) return false
            state.faces = [...(state.faces ?? []), 'live']
            state.lastJpeg = jpegBase64
            return true
        },
    }
    const voice = androidCallVoice(module, emitter)
    return {
        state,
        module,
        emitter,
        voice,
        emitCapture(bytes) {
            emitter.emit('droverVoiceCapture', bytesToBase64(Uint8Array.from(bytes)))
        },
        emitPlayed(ms) {
            state.playedMs = ms
            emitter.emit('droverVoicePlayed', ms)
        },
        emitInterruption(began, canResume = true) {
            emitter.emit('droverVoiceInterruption', { began, canResume })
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
        ended: false,
    }
    return {
        state,
        async open(request) {
            state.opens.push(request)
            if (state.openFails) throw new Error('socket fail')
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
        advance(ms) {
            for (const item of ticks) item.tick(ms ?? item.milliseconds)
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
    for (let i = 0; i < 60; i++) {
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

function androidHost(native, sockets, extras = {}) {
    return createAndroidCallHost({
        voice: native.voice,
        fetch: createAndroidCallFetch(globalThis.fetch),
        connect: createAndroidCallConnect(sockets),
        clock: fakeClock(),
        ...extras,
    })
}

test('Android voice host uses existing shared call actions', () => {
    for (const action of callActions) assert.equal(implementedActions.includes(action), true)
})

test('callStatus never starts a call, never prompts for permission, and never fetches capabilities', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const native = fakeAndroidVoice()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, androidHost(native, sockets))
        const status = await request('callStatus', scope)
        assert.deepEqual(status, { available: true, videoAvailable: false, view: null })
        assert.equal(native.state.requests, 0)
        assert.equal(sockets.state.opens.length, 0)
        assert.equal(server.seen.some((item) => item.path.includes('/call')), false)
    } finally {
        await server.close()
    }
})

test('missing Android voice or socket native module fails closed and never prompts', async () => {
    const server = await serveCall()
    const native = fakeAndroidVoice()
    try {
        const request = await signedTransport(
            server.origin,
            androidHost(native, fakeSocketNative(), { available: false }),
        )
        const status = await request('callStatus', scope)
        assert.deepEqual(status, { available: false, videoAvailable: false, view: null })
        const started = await request('startCall', { ...scope, video: true })
        assert.deepEqual(started, { available: false, videoAvailable: false, view: null })
        assert.equal(native.state.requests, 0)
        assert.equal(server.seen.some((item) => item.path.includes('/call')), false)
    } finally {
        await server.close()
    }
})

test('startCall checks capabilities, prompts only after start, authenticates socket, and offers a live face when authorized', async () => {
    const server = await serveCall({ capabilities: { videoAvailable: true } })
    const native = fakeAndroidVoice()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, androidHost(native, sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'live-m', voice: 'alloy' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => native.state.microphoneOpen)

        assert.equal(native.state.requests, 1)
        assert.equal(started.available, true)
        assert.equal(started.videoAvailable, true)
        assert.equal(started.view.authorization, 'upgrade')
        assert.equal(started.view.face, 'still')
        assert.equal(started.view.videoRequested, true)
        assert.equal(started.view.audio.playback, 'open')
        assert.equal(JSON.stringify(started).includes('access-1'), false)

        const caps = server.seen.filter((item) => item.path.endsWith('/call/capabilities'))
        assert.equal(caps.length, 1)
        assert.equal(caps[0].path, '/api/spaces/space-a/threads/thread-1/call/capabilities')
        assert.equal(caps[0].headers.authorization, 'Bearer access-1')
        assert.equal(caps[0].headers.origin, undefined)

        const probe = server.seen.find((item) => item.path.endsWith('/call'))
        assert.equal(probe.headers.authorization, 'Bearer access-1')
        assert.equal(probe.headers.origin, undefined)

        assert.equal(sockets.state.opens.length, 1)
        assert.equal(sockets.state.opens[0].headers.Authorization, 'Bearer access-1')
        assert.equal(sockets.state.opens[0].headers.Origin, undefined)
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), true)
        assert.match(sockets.state.opens[0].url, /avatar=1&video=narrow&vf=bin&va=1$/)
        assert.equal(sockets.state.opens[0].url.includes('access-1'), false)

        const videoOff = await request('videoCall', { ...scope, on: false })
        assert.equal(videoOff.videoAvailable, true)
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_off')),
            true,
        )
        const video = await request('videoCall', { ...scope, on: true })
        assert.equal(video.videoAvailable, true)
        assert.equal(
            sockets.state.sent.some((item) => item.text?.includes('video_on')),
            true,
        )

        // Mute drops capture locally without sending a mute frame.
        native.emitCapture([1, 0, 2, 0])
        assert.equal(sockets.state.sent.filter((item) => item.data).length, 1)
        const muted = await request('muteCall', { ...scope, muted: true })
        assert.equal(muted.view.audio.muted, true)
        native.emitCapture([3, 0, 4, 0])
        assert.equal(sockets.state.sent.filter((item) => item.data).length, 1)

        // Playback, interruption flush, and heardMs from droverVoicePlayed.
        sockets.push({ done: false, data: bytesToBase64(Uint8Array.from([10, 0, 20, 0])) })
        await waitFor(() => native.state.queued.length === 1)
        native.emitPlayed(240)
        sockets.push({ done: false, text: JSON.stringify({ type: 'person_started' }) })
        await waitFor(() => native.state.flushes === 1)
        const interrupt = sockets.state.sent.find((item) => item.text?.includes('"interrupt"'))
        assert.ok(interrupt)
        assert.deepEqual(JSON.parse(interrupt.text), { type: 'interrupt', heardMs: 240 })

        // Hangup cleans up mic, speaker, and socket idempotently.
        const ended = await request('endCall', scope)
        assert.equal(ended.view, null)
        assert.equal(native.state.microphoneOpen, false)
        assert.equal(native.state.speakerOpen, false)
        assert.ok(sockets.state.closed.length >= 1)
    } finally {
        await server.close()
    }
})

test('permission denial reports the Android settings sentence and keeps the upgrade classification', async () => {
    const server = await serveCall()
    const native = fakeAndroidVoice({ availability: 'permission' })
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, androidHost(native, sockets))
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', scope)
        assert.equal(native.state.requests, 1)
        assert.equal(started.view.authorization, 'upgrade')
        assert.equal(started.view.phase, 'not-started')
        assert.match(started.view.problem, /Android's settings, under Apps and Permissions/)
        assert.equal(native.state.microphoneOpen, false)
        assert.equal(native.state.speakerOpen, false)
    } finally {
        await server.close()
    }
})

test('hanging up or switching spaces during capabilities or permission prevents a late call', async () => {
    for (const mode of ['cap-hangup', 'cap-space', 'perm-hangup', 'perm-space']) {
        const held = Promise.withResolvers()
        const server = await serveCall({
            capabilities: mode.startsWith('cap-')
                ? { videoAvailable: true, hold: () => held.promise }
                : { videoAvailable: false },
        })
        const native = fakeAndroidVoice()
        const perm = Promise.withResolvers()
        if (mode.startsWith('perm-')) {
            native.voice.requestMicrophone = () => {
                native.state.requests += 1
                return perm.promise
            }
        }
        const sockets = fakeSocketNative()
        try {
            const request = await signedTransport(server.origin, androidHost(native, sockets))
            const pending = request('startCall', scope)
            if (mode.startsWith('cap-')) {
                await waitFor(() => server.seen.some((item) => item.path.endsWith('/call/capabilities')))
            } else {
                await waitFor(() => native.state.requests === 1)
                await assert.rejects(request('startCall', scope), /already starting/)
            }
            const switchSpace = mode.endsWith('space')
            const target = switchSpace ? { ...scope, space: 'space-b' } : scope
            await request(switchSpace ? 'callStatus' : 'endCall', target)
            held.resolve()
            perm.resolve('ok')
            await assert.rejects(pending, /cancelled|session changed/)
            if (mode.startsWith('cap-')) assert.equal(native.state.requests, 0, mode)
            assert.equal(server.seen.some((item) => item.path.endsWith('/call')), false, mode)
            assert.equal(sockets.state.opens.length, 0, mode)
            assert.equal((await request('callStatus', target)).view, null, mode)
        } finally {
            held.resolve()
            perm.resolve('ok')
            await server.close()
        }
    }
})

test('capabilities timeout or refusal still proceeds with audio-only call', async () => {
    const server = await serveCall({ capabilities: { hang: true } })
    const native = fakeAndroidVoice()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(
            server.origin,
            androidHost(native, sockets, { capabilitiesTimeoutMs: 40 }),
        )
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        const started = await request('startCall', { ...scope, video: true })
        await waitFor(() => native.state.microphoneOpen)
        assert.equal(started.available, true)
        assert.equal(started.videoAvailable, false)
        assert.equal(started.view.authorization, 'upgrade')
        assert.equal(sockets.state.opens[0].url.includes('avatar=1'), false)
    } finally {
        await server.close()
    }
})

test('refused probe never opens Android socket, speaker, or microphone', async () => {
    const server = await serveCall({ probe: 409, title: 'This bot cannot take a call right now.' })
    const native = fakeAndroidVoice()
    const sockets = fakeSocketNative()
    try {
        const request = await signedTransport(server.origin, androidHost(native, sockets))
        const started = await request('startCall', scope)
        assert.equal(started.view.authorization, 'refused')
        assert.equal(started.view.problem, 'This bot cannot take a call right now.')
        assert.equal(sockets.state.opens.length, 0)
        assert.equal(native.state.speakerOpen, false)
        assert.equal(native.state.microphoneOpen, false)
    } finally {
        await server.close()
    }
})

test('without hardware echo cancellation the 600 ms echo guard suppresses capture', async () => {
    const server = await serveCall()
    const native = fakeAndroidVoice({ cancelsEcho: false })
    const sockets = fakeSocketNative()
    const clock = fakeClock()
    try {
        const session = createSession({ mode: 'device', store: memoryStore(), fetch: globalThis.fetch })
        session.bind(server.origin)
        await session.signIn(user.email, password)
        session.useSpace(user.email, 'space-a')

        const call = await createAndroidCall({
            session,
            threadId: 'thread-1',
            voice: native.voice,
            fetch: createAndroidCallFetch(globalThis.fetch),
            connect: createAndroidCallConnect(sockets),
            clock,
            requestPermission: false,
        })
        assert.equal(native.state.requests, 0)
        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }) })
        await call.start()
        await waitFor(() => native.state.microphoneOpen)

        sockets.push({ done: false, data: bytesToBase64(Uint8Array.from([5, 0, 6, 0])) })
        await waitFor(() => native.state.queued.length === 1)
        assert.equal(call.view().audio.echoGuard, true)

        native.emitCapture([1, 0, 2, 0])
        assert.equal(sockets.state.sent.filter((item) => item.data).length, 0)

        clock.advance(600)
        assert.equal(call.view().audio.echoGuard, false)
        native.emitCapture([1, 0, 2, 0])
        assert.equal(sockets.state.sent.filter((item) => item.data).length, 1)
        call.close()
    } finally {
        await server.close()
    }
})

test('Android socket refuses URLs outside the signed-in origin, space, or thread path', async () => {
    const connect = createAndroidCallConnect(fakeSocketNative())
    const callScope = {
        origin: 'https://drover.example',
        accountId: 'user-1',
        spaceId: 'space-a',
        threadId: 'thread-1',
        mode: 'device',
        head: 'android',
        bearer: () => 'token',
        cookie: () => null,
        current: () => true,
    }
    await assert.rejects(
        () => connect('wss://other.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', callScope),
        /could not be connected/,
    )
    await assert.rejects(
        () => connect('wss://drover.example/api/spaces/space-b/threads/thread-1/call?vf=bin&va=1', callScope),
        /could not be connected/,
    )
    await assert.rejects(
        () => connect('wss://user:secret@drover.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', callScope),
        /could not be connected/,
    )
})

test('native call routes work when URL only accepts HTTP and HTTPS', async () => {
    const OriginalURL = globalThis.URL
    globalThis.URL = class extends OriginalURL {
        constructor(input, base) {
            if (/^wss?:/.test(input) || /^wss?:/.test(base)) throw new TypeError('Unsupported scheme')
            super(input, base)
        }
    }
    try {
        const origin = 'https://drover.example:8443'
        const url = callSocketUrl(origin, 'a', 'b', 'vf=bin&va=1')
        assert.equal(url, 'wss://drover.example:8443/api/spaces/a/threads/b/call?vf=bin&va=1')
        const connect = createAndroidCallConnect(fakeSocketNative())
        const scope = {
            origin, spaceId: 'a', threadId: 'b', mode: 'device',
            current: () => true, bearer: () => null, cookie: () => null,
        }
        const socket = await connect(url, scope)
        socket.close()
        const avatar = await connect(url.replace('vf=bin&va=1', 'avatar=1&video=narrow&vf=bin&va=1'), scope)
        avatar.close()
        await assert.rejects(connect(url + '&avatar=1', scope), /could not be connected/)
    } finally {
        globalThis.URL = OriginalURL
    }
})

test('audio flows both ways when the clock ticks during slow native opens', async () => {
    const server = await serveCall()
    const native = fakeAndroidVoice()
    const sockets = fakeSocketNative()
    const clock = fakeClock()
    const control = serialExecutor(native.module)
    try {
        const request = await signedTransport(server.origin, androidHost(native, sockets, { clock }))
        const starting = request('startCall', scope)
        await waitFor(() => control.opening === 'openSpeaker')
        clock.advance()
        control.finishOpen()
        await starting
        await control.idle()
        assert.equal(native.state.speakerOpen, true)

        sockets.push({ done: false, text: JSON.stringify({ type: 'ready', model: 'live-m', voice: 'alloy' }) })
        await waitFor(() => control.opening === 'openMicrophone')
        clock.advance()
        control.finishOpen()
        await control.idle()
        assert.equal(native.state.microphoneOpen, true)

        sockets.push({ done: false, data: bytesToBase64(Uint8Array.from([10, 0, 20, 0])) })
        await waitFor(() => native.state.queued.length === 1)
        native.emitCapture([1, 0, 2, 0])
        await waitFor(() => sockets.state.sent.some((item) => item.data))

        await request('endCall', scope)
        await control.idle()
        assert.equal(native.state.speakerOpen, false)
        assert.equal(native.state.microphoneOpen, false)
    } finally {
        await server.close()
    }
})

/** Runs opens and closes in order, as DroverVoiceModule's control thread does, and holds each open. */
function serialExecutor(module) {
    let tail = Promise.resolve()
    let finish = () => {}
    const control = {
        opening: null,
        finishOpen() {
            control.opening = null
            finish()
        },
        idle: () => tail,
    }
    const post = (work) => {
        const done = tail.then(work)
        tail = done.then(
            () => {},
            () => {},
        )
        return done
    }
    for (const name of ['openSpeaker', 'openMicrophone']) {
        const open = module[name]
        module[name] = () =>
            post(async () => {
                control.opening = name
                await new Promise((resolve) => {
                    finish = resolve
                })
                return open()
            })
    }
    for (const name of ['closeSpeaker', 'closeMicrophone']) {
        const close = module[name]
        module[name] = () => {
            void post(close)
        }
    }
    return control
}
