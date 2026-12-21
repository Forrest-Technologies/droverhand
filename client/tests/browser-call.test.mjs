import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import http from 'node:http'
import { resolve } from 'node:path'
import test from 'node:test'
import { createBrowserCallConnect } from '../src/browserCallSocket.ts'
import { browserDraftStore, createBrowserEntryTransport } from '../src/browserLiveEntry.ts'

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

function int16Bytes(values) {
    const out = new Uint8Array(values.length * 2)
    const view = new DataView(out.buffer)
    for (let i = 0; i < values.length; i += 1) view.setInt16(i * 2, values[i], true)
    return out
}

function readInt16(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    const values = []
    for (let i = 0; i + 1 < bytes.byteLength; i += 2) values.push(view.getInt16(i, true))
    return values
}

function fakeAudioHost(options = {}) {
    const state = {
        getUserMediaCalls: 0,
        contexts: [],
        streams: [],
        permissionError: options.permissionError ?? null,
        holdGetUserMedia: options.holdGetUserMedia ?? null,
    }
    const audio = {
        cancelsEcho: options.cancelsEcho ?? true,
        reducedMotion: options.reducedMotion ?? false,
        narrow: options.narrow ?? false,
        async getUserMedia(constraints) {
            state.getUserMediaCalls += 1
            state.lastConstraints = constraints
            if (state.holdGetUserMedia) await state.holdGetUserMedia()
            if (state.permissionError) throw state.permissionError
            const track = {
                stopped: 0,
                stop() {
                    this.stopped += 1
                },
                getSettings() {
                    return { echoCancellation: audio.cancelsEcho }
                },
            }
            const stream = {
                track,
                getTracks() {
                    return [track]
                },
            }
            state.streams.push(stream)
            return stream
        },
        createAudioContext(init) {
            const context = {
                sampleRate: options.sampleRate ?? init?.sampleRate ?? 24000,
                currentTime: 0,
                state: 'running',
                destination: { kind: 'destination' },
                sources: [],
                processors: [],
                gains: [],
                closes: 0,
                resumes: 0,
                resume() {
                    this.resumes += 1
                    return Promise.resolve()
                },
                close() {
                    this.closes += 1
                    this.state = 'closed'
                    return Promise.resolve()
                },
                createBuffer(_channels, length, sampleRate) {
                    const data = new Float32Array(length)
                    return {
                        sampleRate,
                        data,
                        getChannelData: () => data,
                    }
                },
                createBufferSource() {
                    const source = {
                        buffer: null,
                        onended: null,
                        startedAt: null,
                        stopped: 0,
                        disconnected: 0,
                        connect() {},
                        disconnect() {
                            this.disconnected += 1
                        },
                        start(when = 0) {
                            this.startedAt = when
                        },
                        stop() {
                            this.stopped += 1
                        },
                    }
                    this.sources.push(source)
                    return source
                },
                createMediaStreamSource() {
                    return { connect() {}, disconnect() {} }
                },
                createScriptProcessor() {
                    const node = {
                        onaudioprocess: null,
                        connect() {},
                        disconnect() {},
                        emit(samples) {
                            const input = samples instanceof Float32Array ? samples : Float32Array.from(samples)
                            this.onaudioprocess?.({
                                inputBuffer: { getChannelData: () => input },
                                outputBuffer: { getChannelData: () => new Float32Array(input.length) },
                            })
                        },
                    }
                    this.processors.push(node)
                    return node
                },
                createGain() {
                    const gain = { gain: { value: 1 }, connect() {}, disconnect() {} }
                    this.gains.push(gain)
                    return gain
                },
            }
            state.contexts.push(context)
            return context
        },
    }
    return { audio, state }
}

function fakeWebSocketFactory({ failOpen = false } = {}) {
    const instances = []
    class FakeWebSocket {
        constructor(url) {
            this.url = url
            this.binaryType = ''
            this.sent = []
            this.closed = false
            this.onopen = null
            this.onmessage = null
            this.onerror = null
            this.onclose = null
            instances.push(this)
            queueMicrotask(() => {
                if (failOpen) {
                    this.onerror?.()
                    this.onclose?.()
                } else {
                    this.onopen?.()
                }
            })
        }
        send(data) {
            this.sent.push(data)
        }
        close() {
            if (this.closed) return
            this.closed = true
            this.onclose?.()
        }
        deliverText(frame) {
            this.onmessage?.({ data: JSON.stringify(frame) })
        }
        deliverBinary(bytes) {
            this.onmessage?.({ data: bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) })
        }
    }
    return { WebSocket: FakeWebSocket, instances }
}

function fakeClock() {
    const ticks = []
    return {
        ticks,
        every(milliseconds, tick) {
            const entry = { milliseconds, tick }
            ticks.push(entry)
            return () => {
                const index = ticks.indexOf(entry)
                if (index >= 0) ticks.splice(index, 1)
            }
        },
        advance(times = 1) {
            for (let i = 0; i < times; i += 1) {
                for (const item of [...ticks]) item.tick(item.milliseconds)
            }
        },
    }
}

function fakePageEvents() {
    const listeners = new Set()
    return {
        listeners,
        addEventListener(type, listener) {
            assert.equal(type, 'pagehide')
            listeners.add(listener)
        },
        removeEventListener(type, listener) {
            assert.equal(type, 'pagehide')
            listeners.delete(listener)
        },
        firePageHide() {
            for (const listener of [...listeners]) listener()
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
    await new Promise((done) => server.listen(0, '127.0.0.1', done))
    return {
        origin: `http://127.0.0.1:${server.address().port}`,
        close: () =>
            new Promise((done) => {
                server.closeAllConnections()
                server.close(() => done())
            }),
    }
}

function body(req) {
    return new Promise((done, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => {
            const text = Buffer.concat(chunks).toString()
            done(text ? JSON.parse(text) : undefined)
        })
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', cookies = [] } = {}) {
    res.writeHead(status, { 'content-type': type, 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : JSON.stringify(value))
}

async function serveBrowserCall({
    probe = 426,
    title = 'Open a live call as a WebSocket.',
    capabilities = { videoAvailable: false },
} = {}) {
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
            send(res, 200, user, { cookies: ['__Host-Drover.Session=browser-cookie; Path=/; HttpOnly'] })
            return
        }
        if (url.pathname === '/api/sign-out') {
            send(res, 204, '', { cookies: ['__Host-Drover.Session=; Path=/; Max-Age=0'] })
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
            const status = capabilities?.status ?? 200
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
    for (let i = 0; i < 60; i += 1) {
        if (predicate()) return
        await new Promise((done) => setTimeout(done, 10))
    }
    throw new Error('The browser call did not reach the expected state.')
}

async function signedBrowserTransport(origin, callHost) {
    const jar = new Map()
    const request = createBrowserEntryTransport({
        pageOrigin: origin,
        store: browserDraftStore(),
        readCookie: () => 'XSRF-TOKEN=anti',
        fetch: async (url, init) => {
            const headers = new Headers(init.headers)
            assert.equal(headers.get('authorization'), null)
            assert.equal(headers.get('cookie'), null)
            assert.equal(init.credentials, 'include')
            if (jar.size) headers.set('cookie', [...jar].map(([name, value]) => `${name}=${value}`).join('; '))
            const response = await fetch(url, { ...init, headers })
            for (const cookie of response.headers.getSetCookie?.() ?? []) {
                const pair = cookie.split(';', 1)[0]
                const eq = pair.indexOf('=')
                if (eq > 0) jar.set(pair.slice(0, eq), pair.slice(eq + 1))
            }
            return response
        },
        callHost,
    })
    await request('login', { address: origin, email: user.email, password })
    return request
}

test('without browser audio or WebSocket, browser call host reports unavailable and opens nothing', async () => {
    const server = await serveBrowserCall()
    try {
        const request = await signedBrowserTransport(server.origin, {})
        assert.deepEqual(await request('callStatus', scope), { available: false, videoAvailable: false, view: null })
        assert.deepEqual(await request('startCall', { ...scope, video: true }), {
            available: false,
            videoAvailable: false,
            view: null,
        })
        assert.equal(server.seen.some((item) => item.path.includes('/call')), false)
    } finally {
        await server.close()
    }
})

test('callStatus is passive: explicit start only, no capability probe, no audio, no prompt', async () => {
    const server = await serveBrowserCall({ capabilities: { videoAvailable: true } })
    const fakeAudio = fakeAudioHost()
    const sockets = fakeWebSocketFactory()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock: fakeClock(),
        })
        const status = await request('callStatus', scope)
        assert.deepEqual(status, { available: true, videoAvailable: false, view: null })
        assert.equal(fakeAudio.state.getUserMediaCalls, 0)
        assert.equal(fakeAudio.state.contexts.length, 0)
        assert.equal(sockets.instances.length, 0)
        assert.equal(server.seen.some((item) => item.path.includes('/call')), false)
    } finally {
        await server.close()
    }
})

test('explicit start runs same-origin capability probe and socket with cookies, web audio I/O, interruption, mute, and a live face when capabilities allow', async () => {
    const server = await serveBrowserCall({ capabilities: { videoAvailable: true } })
    const fakeAudio = fakeAudioHost({ sampleRate: 48000 })
    const sockets = fakeWebSocketFactory()
    const clock = fakeClock()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock,
        })

        const started = await request('startCall', { ...scope, video: true })
        assert.equal(started.available, true)
        assert.equal(started.videoAvailable, true)
        assert.equal(started.view.authorization, 'upgrade')
        assert.equal(started.view.phase, 'connecting')
        assert.equal(started.view.face, 'still')
        assert.equal(started.view.audio.playback, 'open')
        assert.equal(started.view.audio.microphone, 'closed')
        assert.deepEqual(started.view.outbound, [])

        // Capabilities GET and call probe both used same-origin session cookie without bearer or antiforgery.
        const capReq = server.seen.find((item) => item.path.endsWith('/call/capabilities'))
        const probeReq = server.seen.find((item) => item.path.endsWith('/call'))
        assert.ok(capReq)
        assert.ok(probeReq)
        assert.equal(capReq.method, 'GET')
        assert.equal(probeReq.method, 'GET')
        assert.match(capReq.headers.cookie ?? '', /__Host-Drover\.Session=browser-cookie/)
        assert.match(probeReq.headers.cookie ?? '', /__Host-Drover\.Session=browser-cookie/)
        assert.equal(capReq.headers.authorization, undefined)
        assert.equal(probeReq.headers.authorization, undefined)
        assert.equal(capReq.headers['x-xsrf-token'], undefined)
        assert.equal(probeReq.headers['x-xsrf-token'], undefined)

        // Same-origin WebSocket asks for a face when capabilities authorize one. No credential in the URL.
        assert.equal(sockets.instances.length, 1)
        const ws = sockets.instances[0]
        const wsUrl = new URL(ws.url)
        assert.equal(wsUrl.origin, server.origin.replace(/^http/, 'ws'))
        assert.equal(wsUrl.pathname, '/api/spaces/space-a/threads/thread-1/call')
        assert.equal(wsUrl.search, '?avatar=1&vf=bin&va=1')

        // Before `ready`: speaker context is open, microphone has NOT been prompted yet.
        assert.equal(fakeAudio.state.contexts.length, 1)
        assert.equal(fakeAudio.state.getUserMediaCalls, 0)

        // `ready` opens the microphone.
        ws.deliverText({ type: 'ready', model: 'live-model', voice: 'alloy', maxMinutes: 10 })
        await waitFor(() => fakeAudio.state.contexts.length === 2)
        const listening = await request('callStatus', scope)
        assert.equal(listening.view.phase, 'listening')
        assert.equal(listening.view.audio.microphone, 'open')
        assert.equal(fakeAudio.state.getUserMediaCalls, 1)

        const videoToggle = await request('videoCall', { ...scope, on: false })
        assert.equal(videoToggle.videoAvailable, true)
        assert.equal(ws.sent.some((item) => typeof item === 'string' && item.includes('video_off')), true)
        ws.sent.length = 0
        const videoOn = await request('videoCall', { ...scope, on: true })
        assert.equal(videoOn.videoAvailable, true)
        assert.equal(ws.sent.some((item) => typeof item === 'string' && item.includes('video_on')), true)
        ws.sent.length = 0

        // Mic capture resamples 48 kHz -> 24 kHz mono PCM16 LE and sends binary WebSocket frame.
        const micCtx = fakeAudio.state.contexts[1]
        micCtx.processors[0].emit([0.5, 0.5, -0.5, -0.5])
        assert.equal(ws.sent.length, 1)
        assert.equal(ws.sent[0] instanceof ArrayBuffer, true)
        assert.deepEqual(readInt16(new Uint8Array(ws.sent[0])), [16384, -16384])
        ws.sent.length = 0

        // Mute drops mic capture while sending no WebSocket frame and letting bot audio play.
        const muted = await request('muteCall', { ...scope, muted: true })
        assert.equal(muted.view.phase, 'muted')
        assert.equal(muted.view.audio.muted, true)
        micCtx.processors[0].emit([0.25, 0.25, 0.25, 0.25])
        assert.equal(ws.sent.length, 0)

        // Bot sends 250 ms of PCM16 audio (6,000 samples = 12,000 bytes).
        const speakerCtx = fakeAudio.state.contexts[0]
        ws.deliverBinary(new Uint8Array(12_000))
        await waitFor(() => speakerCtx.sources.length === 1)
        const speaking = await request('callStatus', scope)
        assert.equal(speaking.view.phase, 'speaking')
        assert.equal(speakerCtx.sources[0].startedAt, 0)

        // Interruption at 120 ms: flushes speaker sources and sends interrupt with heardMs=120.
        speakerCtx.currentTime = 0.12
        ws.deliverText({ type: 'person_started' })
        await waitFor(() => ws.sent.length === 1)
        assert.equal(ws.sent[0], '{"type":"interrupt","heardMs":120}')
        assert.equal(speakerCtx.sources[0].stopped, 1)
        assert.equal(speakerCtx.sources[0].disconnected, 1)
        ws.sent.length = 0

        // Unmute resumes sending mic audio.
        await request('muteCall', { ...scope, muted: false })
        micCtx.processors[0].emit([0.5, 0.5])
        assert.equal(ws.sent.length, 1)
        ws.sent.length = 0

        // End call cleans up WebSocket, mic tracks, AudioContexts, and clock.
        const ended = await request('endCall', scope)
        assert.equal(ended.view, null)
        assert.equal(ws.closed, true)
        assert.equal(ws.sent[0], '{"type":"hangup"}')
        assert.equal(fakeAudio.state.streams[0].track.stopped, 1)
        assert.equal(speakerCtx.closes, 1)
        assert.equal(micCtx.closes, 1)
        assert.equal(clock.ticks.length, 0)
    } finally {
        await server.close()
    }
})

test('echo guard drops capture for 600 ms when browser host reports cancelsEcho: false', async () => {
    const server = await serveBrowserCall()
    const fakeAudio = fakeAudioHost({ cancelsEcho: false })
    const sockets = fakeWebSocketFactory()
    const clock = fakeClock()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock,
        })
        await request('startCall', { ...scope, video: false })
        const ws = sockets.instances[0]
        ws.deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
        await waitFor(() => fakeAudio.state.contexts.length === 2)
        const micCtx = fakeAudio.state.contexts[1]

        // Start bot playback -> engages 600 ms echo guard.
        ws.deliverBinary(int16Bytes([1000, 2000]))
        await waitFor(() => fakeAudio.state.contexts[0].sources.length === 1)
        micCtx.processors[0].emit([0.5, -0.5])
        assert.equal(ws.sent.length, 0)

        // Advance past 600 ms (3 * 250 ms = 750 ms) -> mic capture flows again.
        clock.advance(3)
        micCtx.processors[0].emit([0.5, -0.5])
        assert.equal(ws.sent.length, 1)

        await request('endCall', scope)
    } finally {
        await server.close()
    }
})

test('a refused probe returns the server sentence and opens no socket or Web Audio', async () => {
    const server = await serveBrowserCall({
        probe: 409,
        title: 'The bot is still working in this conversation. Call when it has finished.',
    })
    const fakeAudio = fakeAudioHost()
    const sockets = fakeWebSocketFactory()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock: fakeClock(),
        })
        const started = await request('startCall', { ...scope, video: false })
        assert.equal(started.view.authorization, 'refused')
        assert.equal(started.view.refusalKind, 'not-ready')
        assert.equal(started.view.phase, 'not-started')
        assert.equal(started.view.problem, 'The bot is still working in this conversation. Call when it has finished.')
        assert.equal(sockets.instances.length, 0)
        assert.equal(fakeAudio.state.contexts.length, 0)
        assert.equal(fakeAudio.state.getUserMediaCalls, 0)
        await request('endCall', scope)
    } finally {
        await server.close()
    }
})

test('microphone permission denial after ready keeps upgrade authorization and uses browser site-settings wording', async () => {
    const server = await serveBrowserCall()
    const permissionError = Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' })
    const fakeAudio = fakeAudioHost({ permissionError })
    const sockets = fakeWebSocketFactory()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock: fakeClock(),
        })
        await request('startCall', { ...scope, video: false })
        const ws = sockets.instances[0]
        ws.deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
        await waitFor(() => ws.closed)
        const polled = await request('callStatus', scope)
        assert.equal(polled.view.authorization, 'upgrade')
        assert.equal(polled.view.phase, 'not-started')
        assert.match(polled.view.problem ?? '', /browser's site settings/)
        assert.equal(fakeAudio.state.contexts[0].closes, 1)
        await request('endCall', scope)
    } finally {
        await server.close()
    }
})

test('missing microphone after ready and socket failure after 426 both preserve upgrade authorization and release audio', async () => {
    {
        const server = await serveBrowserCall()
        const notFound = Object.assign(new Error('No microphone'), { name: 'NotFoundError' })
        const fakeAudio = fakeAudioHost({ permissionError: notFound })
        const sockets = fakeWebSocketFactory()
        try {
            const request = await signedBrowserTransport(server.origin, {
                audio: fakeAudio.audio,
                webSocket: sockets.WebSocket,
                clock: fakeClock(),
            })
            await request('startCall', { ...scope, video: false })
            const ws = sockets.instances[0]
            ws.deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
            await waitFor(() => ws.closed)
            const polled = await request('callStatus', scope)
            assert.equal(polled.view.authorization, 'upgrade')
            assert.equal(polled.view.phase, 'not-started')
            assert.match(polled.view.problem ?? '', /no microphone/)
            assert.equal(fakeAudio.state.contexts[0].closes, 1)
            await request('endCall', scope)
        } finally {
            await server.close()
        }
    }

    {
        const server = await serveBrowserCall()
        const fakeAudio = fakeAudioHost()
        const sockets = fakeWebSocketFactory({ failOpen: true })
        try {
            const request = await signedBrowserTransport(server.origin, {
                audio: fakeAudio.audio,
                webSocket: sockets.WebSocket,
                clock: fakeClock(),
            })
            const started = await request('startCall', { ...scope, video: false })
            assert.equal(started.view.authorization, 'upgrade')
            assert.equal(started.view.phase, 'not-started')
            assert.equal(started.view.problem, 'The call could not be connected. Try again.')
            assert.equal(fakeAudio.state.contexts.length, 0)
            assert.equal(fakeAudio.state.getUserMediaCalls, 0)
            await request('endCall', scope)
        } finally {
            await server.close()
        }
    }
})

test('starting a call on another thread closes the previous call and its media tracks first', async () => {
    const server = await serveBrowserCall()
    const fakeAudio = fakeAudioHost()
    const sockets = fakeWebSocketFactory()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock: fakeClock(),
        })
        await request('startCall', { ...scope, thread: 'thread-1', video: false })
        sockets.instances[0].deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
        await waitFor(() => fakeAudio.state.contexts.length === 2)

        const second = await request('startCall', { ...scope, thread: 'thread-2', video: false })
        assert.equal(second.view.authorization, 'upgrade')
        assert.equal(sockets.instances[0].closed, true)
        assert.equal(fakeAudio.state.streams[0].track.stopped, 1)
        assert.equal(fakeAudio.state.contexts[0].closes, 1)
        assert.equal(fakeAudio.state.contexts[1].closes, 1)
        assert.equal(sockets.instances.length, 2)
        assert.match(sockets.instances[1].url, /threads\/thread-2\/call\?vf=bin&va=1$/)
        assert.equal((await request('callStatus', { ...scope, thread: 'thread-1' })).view, null)
        await request('endCall', { ...scope, thread: 'thread-2' })
    } finally {
        await server.close()
    }
})

test('ordered browser socket delivery holds frames arriving while getUserMedia is awaiting user permission', async () => {
    const server = await serveBrowserCall()
    const gate = Promise.withResolvers()
    const fakeAudio = fakeAudioHost({ holdGetUserMedia: () => gate.promise })
    const sockets = fakeWebSocketFactory()
    try {
        const request = await signedBrowserTransport(server.origin, {
            audio: fakeAudio.audio,
            webSocket: sockets.WebSocket,
            clock: fakeClock(),
        })
        await request('startCall', { ...scope, video: false })
        const ws = sockets.instances[0]
        // Server sends ready, then immediately sends bot_saying + audio before user clicks Allow.
        ws.deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
        ws.deliverText({ type: 'bot_saying', text: 'Hello there' })
        ws.deliverBinary(int16Bytes([100, 200]))
        await waitFor(() => fakeAudio.state.getUserMediaCalls === 1)
        // While getUserMedia is pending, queued frames have not run out of order ahead of ready.
        assert.equal(fakeAudio.state.contexts[0].sources.length, 0)
        gate.resolve()
        await waitFor(() => fakeAudio.state.contexts[0].sources.length === 1)
        const status = await request('callStatus', scope)
        assert.equal(status.view.phase, 'speaking')
        assert.equal(status.view.botWords, 'Hello there')
        assert.equal(status.view.audio.microphone, 'open')
        await request('endCall', scope)
    } finally {
        gate.resolve()
        await server.close()
    }
})

test('safe cleanup covers cancel during capabilities, cancel during getUserMedia, space switch, logout, and pagehide', async () => {
    // 1. Cancel during capabilities GET prevents probe, socket, and audio.
    for (const trigger of ['end', 'pagehide']) {
        const pageEvents = fakePageEvents()
        const held = Promise.withResolvers()
        const server = await serveBrowserCall({ capabilities: { videoAvailable: true, hold: () => held.promise } })
        const fakeAudio = fakeAudioHost()
        const sockets = fakeWebSocketFactory()
        try {
            const request = await signedBrowserTransport(server.origin, {
                audio: fakeAudio.audio,
                webSocket: sockets.WebSocket,
                clock: fakeClock(),
                pageEvents,
            })
            const pending = request('startCall', { ...scope, video: false })
            await waitFor(() => server.seen.some((item) => item.path.endsWith('/call/capabilities')))
            await assert.rejects(() => request('startCall', { ...scope, video: false }), /already starting/)
            if (trigger === 'pagehide') pageEvents.firePageHide()
            else await request('endCall', scope)
            held.resolve()
            await assert.rejects(pending, /cancelled|session changed/)
            assert.equal(pageEvents.listeners.size, 0)
            assert.equal(server.seen.some((item) => item.path.endsWith('/call')), false)
            assert.equal(sockets.instances.length, 0)
            assert.equal(fakeAudio.state.getUserMediaCalls, 0)
        } finally {
            held.resolve()
            await server.close()
        }
    }

    // 2. End call during pending getUserMedia stops the late track and cleans up.
    {
        const gate = Promise.withResolvers()
        const server = await serveBrowserCall()
        const fakeAudio = fakeAudioHost({ holdGetUserMedia: () => gate.promise })
        const sockets = fakeWebSocketFactory()
        try {
            const request = await signedBrowserTransport(server.origin, {
                audio: fakeAudio.audio,
                webSocket: sockets.WebSocket,
                clock: fakeClock(),
            })
            await request('startCall', { ...scope, video: false })
            sockets.instances[0].deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
            await waitFor(() => fakeAudio.state.getUserMediaCalls === 1)
            await request('endCall', scope)
            gate.resolve()
            await waitFor(() => fakeAudio.state.streams.length === 1 && fakeAudio.state.streams[0].track.stopped === 1)
            assert.equal(fakeAudio.state.contexts.length, 1)
            assert.equal(fakeAudio.state.contexts[0].closes, 1)
            assert.equal(sockets.instances[0].closed, true)
        } finally {
            gate.resolve()
            await server.close()
        }
    }

    // 3. Space switch, logout, and pagehide each tear down active call and detach listeners.
    for (const trigger of ['space-switch', 'logout', 'pagehide']) {
        const server = await serveBrowserCall()
        const fakeAudio = fakeAudioHost()
        const sockets = fakeWebSocketFactory()
        const pageEvents = fakePageEvents()
        const clock = fakeClock()
        try {
            const request = await signedBrowserTransport(server.origin, {
                audio: fakeAudio.audio,
                webSocket: sockets.WebSocket,
                clock,
                pageEvents,
            })
            await request('startCall', { ...scope, video: false })
            sockets.instances[0].deliverText({ type: 'ready', model: 'live-model', voice: 'alloy' })
            await waitFor(() => fakeAudio.state.contexts.length === 2)
            assert.equal(pageEvents.listeners.size, 1)

            if (trigger === 'space-switch') {
                const other = await request('callStatus', { account: user.email, space: 'space-b', thread: 'thread-1' })
                assert.equal(other.view, null)
            } else if (trigger === 'logout') {
                await request('logout')
            } else {
                pageEvents.firePageHide()
            }

            assert.equal(sockets.instances[0].closed, true, trigger)
            assert.equal(fakeAudio.state.streams[0].track.stopped, 1, trigger)
            assert.equal(fakeAudio.state.contexts[0].closes, 1, trigger)
            assert.equal(fakeAudio.state.contexts[1].closes, 1, trigger)
            assert.equal(pageEvents.listeners.size, 0, trigger)
            assert.equal(clock.ticks.length, 0, trigger)
        } finally {
            await server.close()
        }
    }
})

test('capabilities 404, 403, malformed body, and timeout still start voice-only without promising video', async () => {
    const cases = [
        { name: 'missing', capabilities: { status: 404 } },
        { name: 'forbidden', capabilities: { status: 403 } },
        { name: 'malformed', capabilities: { raw: '{', type: 'application/json' } },
        { name: 'timeout', capabilities: { hang: true } },
    ]
    for (const item of cases) {
        const server = await serveBrowserCall({ capabilities: item.capabilities })
        const fakeAudio = fakeAudioHost()
        const sockets = fakeWebSocketFactory()
        try {
            const request = await signedBrowserTransport(server.origin, {
                audio: fakeAudio.audio,
                webSocket: sockets.WebSocket,
                clock: fakeClock(),
                capabilitiesTimeoutMs: 40,
            })
            const started = await request('startCall', { ...scope, video: true })
            assert.equal(started.available, true, item.name)
            assert.equal(started.videoAvailable, false, item.name)
            assert.equal(started.view.authorization, 'upgrade', item.name)
            assert.equal(sockets.instances[0].url.includes('avatar=1'), false, item.name)
            await request('endCall', scope)
        } finally {
            await server.close()
        }
    }
})

test('same-origin browser socket connector refuses foreign origins, credentials in URL, wrong paths, and device scopes', async () => {
    const sockets = fakeWebSocketFactory()
    const connect = createBrowserCallConnect({
        pageOrigin: 'https://drover.example',
        webSocket: sockets.WebSocket,
    })
    const validScope = {
        origin: 'https://drover.example',
        accountId: 'user-1',
        spaceId: 'space-a',
        threadId: 'thread-1',
        mode: 'browser',
        head: 'browser',
        bearer: () => null,
        cookie: () => null,
        current: () => true,
    }
    await assert.rejects(
        () => connect('wss://other.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', validScope),
        /could not be connected/,
    )
    await assert.rejects(
        () => connect('ws://drover.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', validScope),
        /could not be connected/,
    )
    await assert.rejects(
        () => connect('wss://user:pass@drover.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', validScope),
        /could not be connected/,
    )
    await assert.rejects(
        () => connect('wss://drover.example/api/spaces/space-b/threads/thread-1/call?vf=bin&va=1', validScope),
        /could not be connected/,
    )
    await assert.rejects(
        () =>
            connect('wss://drover.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', {
                ...validScope,
                mode: 'device',
            }),
        /could not be connected/,
    )
    await assert.rejects(
        () =>
            connect('wss://drover.example/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1', {
                ...validScope,
                current: () => false,
            }),
        /another space/,
    )
    assert.equal(sockets.instances.length, 0)
})

test('browser voice host modules stay CSP-safe and free of native or pilot dependencies', () => {
    const root = resolve(import.meta.dirname, '..')
    for (const rel of [
        'src/call/browserAudio.ts',
        'src/call/browserAvatar.ts',
        'src/call/avatarSync.ts',
        'src/call/jpeg.ts',
        'src/browserCallSocket.ts',
        'src/browserCall.ts',
        'src/browserCallRuntime.ts',
        'src/browserLiveEntry.ts',
    ]) {
        const source = readFileSync(resolve(root, rel), 'utf8')
        assert.doesNotMatch(source, /\beval\(/, rel)
        assert.doesNotMatch(source, /new Function\b/, rel)
        assert.doesNotMatch(source, /createObjectURL/, rel)
        assert.doesNotMatch(source, /audioWorklet/i, rel)
        assert.doesNotMatch(source, /NativeModules/, rel)
        assert.doesNotMatch(source, /pilotRequest/, rel)
    }
})
