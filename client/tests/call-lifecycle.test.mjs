import assert from 'node:assert/strict'
import fs from 'node:fs'
import http from 'node:http'
import path from 'node:path'
import test from 'node:test'
import { matches, sampleSpaceId, sampleThreadId, writeAvatarFrame } from '../../contracts/voice/protocol.mjs'
import { browserCallSocket, createLiveCall, limits, sameCallScope } from '../src/call/index.ts'

const fixtureDirectory = path.join(import.meta.dirname, '../../contracts/voice/fixtures')
const accountId = '00000000-0000-4000-8000-0000000000aa'

function loadFixtures() {
    return fs
        .readdirSync(fixtureDirectory)
        .filter((name) => name.endsWith('.json'))
        .sort()
        .map((name) => JSON.parse(fs.readFileSync(path.join(fixtureDirectory, name), 'utf8')))
}

function deferred() {
    let resolve
    let reject
    const promise = new Promise((done, fail) => {
        resolve = done
        reject = fail
    })
    return { promise, resolve, reject }
}

function pcm(hex) {
    return Uint8Array.from(Buffer.from(hex, 'hex'))
}

function incoming(frame) {
    if (frame.kind === 'text') return JSON.stringify(frame.frame)
    if (frame.kind === 'audio') return pcm(frame.pcmHex.repeat(frame.repeat ?? 1))
    if (frame.kind === 'avatar') {
        const packed = writeAvatarFrame(Buffer.from(frame.jpegHex, 'hex'), frame.answer ?? null, frame.audioMs ?? null)
        return new Uint8Array(packed)
    }
    throw new Error(`Unknown frame kind ${frame.kind}.`)
}

function jsonResponse(status, title) {
    return {
        status,
        headers: { get: () => 'application/problem+json' },
        text: async () => (title ? JSON.stringify({ title, status }) : ''),
    }
}

function fakeMicrophone(availability) {
    return {
        availability,
        isOpen: false,
        opens: 0,
        onPcm: null,
        open(onPcm) {
            this.isOpen = true
            this.opens += 1
            this.onPcm = onPcm
        },
        close() {
            this.isOpen = false
        },
    }
}

function fakeSpeaker(cancelsEcho) {
    return {
        cancelsEcho,
        isOpen: false,
        opens: 0,
        queued: 0,
        played: 0,
        flushes: 0,
        open() {
            this.isOpen = true
            this.opens += 1
        },
        enqueue(bytes) {
            this.queued += bytes.byteLength
        },
        flush() {
            this.queued = 0
            this.flushes += 1
        },
        playedMs() {
            return this.played
        },
        close() {
            this.isOpen = false
            this.queued = 0
        },
    }
}

function fakeAvatar(session) {
    return {
        reducedMotion: session.reducedMotion === true,
        narrow: session.narrow === true,
        offersVideo: session.offersVideo === true,
        policyAllowsAvatar: session.policyAllowsAvatar !== false,
        last: null,
        pictures: 0,
        showStill() {
            this.last = 'still'
        },
        showLive(jpeg) {
            assert.equal(jpeg.byteLength > 0, true)
            this.last = 'live'
            this.pictures += 1
        },
        showStalled() {
            this.last = 'stalled'
        },
    }
}

function fakeSocket() {
    const sent = []
    let message = async () => {}
    let onClose = () => {}
    let closed = false
    return {
        sent,
        send(payload) {
            sent.push(payload)
        },
        close() {
            if (closed) return
            closed = true
            onClose()
        },
        subscribe(listener) {
            message = (data) => listener.message(data)
            onClose = () => listener.close()
        },
        deliver(data) {
            return message(data)
        },
    }
}

function assertSent(socket, outbound) {
    assert.equal(socket.sent.length, outbound.length, JSON.stringify(outbound))
    outbound.forEach((expected, index) => {
        const actual = socket.sent[index]
        if (expected.kind === 'text') {
            assert.equal(actual, expected.json)
            return
        }
        assert.equal(Buffer.from(actual).toString('hex'), expected.pcmHex)
    })
    socket.sent.length = 0
}

function assertPorts(microphone, speaker, avatar, seen) {
    assert.equal(microphone.isOpen, seen.audio.microphone === 'open', seen.phase)
    assert.equal(speaker.isOpen, seen.audio.playback === 'open')
    assert.equal(speaker.queued, seen.audio.queuedBytes)
    if (seen.audio.playback === 'closed' && seen.phase === 'connecting') assert.equal(speaker.opens, 0)
    if (seen.audio.microphone === 'closed' && (seen.phase === 'connecting' || seen.phase === 'not-started')) {
        assert.equal(microphone.opens, 0)
    }
    if (seen.face === 'live' || seen.face === 'stalled') assert.equal(avatar.last, seen.face)
    if (seen.face === 'still' && avatar.last !== null) assert.equal(avatar.last, 'still')
}

async function runFixture(spec) {
    const session = spec.session ?? {}
    const microphone = fakeMicrophone(session.capture ?? 'ok')
    const speaker = fakeSpeaker(session.cancelsEcho !== false)
    const avatar = fakeAvatar(session)
    const fetches = []
    let connectGate = null
    let connectUrl = null
    const sockets = []
    let probe = { status: 426, title: null }
    const call = createLiveCall({
        askVideo: session.askVideo === true,
        scope: {
            origin: 'http://127.0.0.1:9',
            accountId,
            spaceId: sampleSpaceId,
            threadId: sampleThreadId,
            mode: 'device',
            head: session.head ?? 'desktop',
            bearer: () => 'fixture-token',
            cookie: () => null,
            current: () => true,
        },
        fetch: async (url, init) => {
            fetches.push({ url, init })
            return jsonResponse(probe.status, probe.title)
        },
        connect: (url) => {
            connectUrl = url
            const socket = fakeSocket()
            sockets.push(socket)
            connectGate = deferred()
            return connectGate.promise.then(() => socket)
        },
        microphone,
        speaker,
        avatar,
    })
    const pending = call.start().then(
        () => ({ ok: true }),
        (error) => ({ ok: false, error }),
    )
    for (const step of spec.steps ?? []) {
        const names = Object.keys(step).filter((key) => key !== 'expect')
        assert.equal(names.length, 1)
        const name = names[0]
        if (name === 'probe') {
            probe = step.probe
            await call.whenProbed
            assert.equal(fetches.length, 1)
            const fetched = new URL(fetches[0].url)
            assert.equal(fetched.pathname, `/api/spaces/${sampleSpaceId}/threads/${sampleThreadId}/call`)
            assert.equal(fetched.search, '')
            assert.equal(fetches[0].init.method, 'GET')
            assert.equal(fetches[0].init.redirect, 'manual')
            assert.equal(fetches[0].init.credentials, 'omit')
            assert.equal(fetches[0].init.headers.get('Authorization'), 'Bearer fixture-token')
            assert.equal(fetches[0].init.headers.get('Origin'), null)
            assert.equal(fetches[0].init.headers.get('Upgrade'), null)
            assert.equal(fetches[0].init.headers.get('X-XSRF-TOKEN'), null)
            assert.equal(microphone.opens, 0)
            assert.equal(speaker.opens, 0)
        } else if (name === 'accept') {
            assert.ok(connectGate)
            connectGate.resolve()
            const started = await pending
            assert.equal(started.ok, true, started.error?.message)
            const socketUrl = new URL(connectUrl)
            assert.equal(socketUrl.protocol, 'ws:')
            assert.equal(socketUrl.pathname, `/api/spaces/${sampleSpaceId}/threads/${sampleThreadId}/call`)
            assert.equal(socketUrl.search.slice(1), call.view().upgrade.query)
        } else if (name === 'socketFailed') {
            connectGate.reject(new Error('down'))
            const started = await pending
            assert.equal(started.ok, true, started.error?.message)
        } else if (name === 'receive') {
            await sockets.at(-1).deliver(incoming(step.receive))
        } else if (name === 'mute') {
            call.mute(step.mute)
        } else if (name === 'capture') {
            const bytes = pcm(step.capture.pcmHex)
            assert.ok(microphone.onPcm)
            microphone.onPcm(bytes)
        } else if (name === 'playedMs') {
            speaker.played = step.playedMs
        } else if (name === 'advance') {
            call.advance(step.advance)
        } else if (name === 'hangup') {
            call.hangup()
        } else if (name === 'disconnect') {
            sockets.at(-1).close()
        } else if (name === 'video') {
            call.setVideo(step.video)
        } else {
            throw new Error(`Unknown action ${name}.`)
        }
        const seen = call.view()
        if (step.expect) matches(seen, step.expect)
        assertPorts(microphone, speaker, avatar, seen)
        const socket = sockets.at(-1)
        if (socket) assertSent(socket, seen.outbound)
    }
}

for (const fixture of loadFixtures()) {
    if (fixture.kind === 'provider-setup' || !fixture.cases) continue
    for (const spec of fixture.cases) {
        test(`${fixture.id}: ${spec.name}`, () => runFixture({ ...spec, id: fixture.id }))
    }
}

function callFor(extra = {}) {
    const microphone = fakeMicrophone(extra.availability ?? 'ok')
    const speaker = fakeSpeaker(extra.cancelsEcho !== false)
    const avatar = fakeAvatar(extra.session ?? {})
    const fetches = []
    let connectGate = null
    const sockets = []
    const scope = {
        origin: extra.origin ?? 'http://127.0.0.1:9',
        accountId,
        spaceId: extra.spaceId ?? sampleSpaceId,
        threadId: extra.threadId ?? sampleThreadId,
        mode: extra.mode ?? 'device',
        head: extra.head ?? 'desktop',
        bearer: extra.bearer ?? (() => 'device-token'),
        cookie: extra.cookie ?? (() => null),
        current: extra.current ?? (() => true),
    }
    const call = createLiveCall({
        askVideo: extra.askVideo === true,
        scope,
        signal: extra.signal,
        fetch:
            extra.fetch ??
            (async (url, init) => {
                fetches.push({ url, init })
                return jsonResponse(extra.status ?? 426, extra.title ?? null)
            }),
        connect: (url) => {
            const socket = fakeSocket()
            socket.url = url
            sockets.push(socket)
            connectGate = deferred()
            return connectGate.promise.then(() => socket)
        },
        microphone,
        speaker,
        avatar,
    })
    return { call, microphone, speaker, avatar, fetches, sockets, accept: () => connectGate.resolve() }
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

test('a device probe sends that space’s bearer and opens the socket only after 426', async () => {
    const seen = []
    const server = await listen((req, res) => {
        seen.push({ method: req.method, url: req.url, headers: req.headers })
        res.writeHead(426, { 'content-type': 'application/problem+json' })
        res.end(JSON.stringify({ title: 'Open a live call as a WebSocket.', status: 426 }))
    })
    try {
        const microphone = fakeMicrophone('ok')
        const speaker = fakeSpeaker(true)
        const avatar = fakeAvatar({})
        let socketUrl = null
        const call = createLiveCall({
            scope: {
                origin: server.origin,
                accountId,
                spaceId: sampleSpaceId,
                threadId: sampleThreadId,
                mode: 'device',
                head: 'desktop',
                bearer: () => 'token-a',
                cookie: () => 'session=ignored',
                current: () => true,
            },
            fetch: globalThis.fetch,
            connect: async (url) => {
                socketUrl = url
                return fakeSocket()
            },
            microphone,
            speaker,
            avatar,
        })
        const pending = call.start()
        await call.whenProbed
        assert.equal(microphone.opens, 0)
        assert.equal(speaker.opens, 0)
        assert.equal(seen.length, 1)
        assert.equal(seen[0].method, 'GET')
        assert.equal(seen[0].url, `/api/spaces/${sampleSpaceId}/threads/${sampleThreadId}/call`)
        assert.equal(seen[0].headers.authorization, 'Bearer token-a')
        assert.equal(seen[0].headers.origin, undefined)
        assert.equal(seen[0].headers.upgrade, undefined)
        assert.equal(seen[0].headers.cookie, undefined)
        assert.equal(call.view().authorization, 'upgrade')
        assert.equal(call.view().phase, 'connecting')
        await pending
        assert.equal(microphone.opens, 0)
        assert.equal(speaker.opens, 1)
        assert.equal(call.view().audio.microphone, 'closed')
        assert.equal(call.view().audio.playback, 'open')
        const opened = new URL(socketUrl)
        assert.equal(opened.protocol, 'ws:')
        assert.equal(opened.search, '?vf=bin&va=1')
        call.close()
        assert.equal(call.view().phase, 'idle')
        assert.equal(microphone.isOpen, false)
        assert.equal(speaker.isOpen, false)
    } finally {
        await server.close()
    }
})

test('a refused probe uses the server sentence and never opens a socket or a microphone', async () => {
    const harness = callFor({ status: 403, title: 'A live call can only be opened from DroverHand itself.' })
    const pending = harness.call.start()
    await harness.call.whenProbed
    await pending
    const seen = harness.call.view()
    assert.equal(seen.authorization, 'refused')
    assert.equal(seen.refusalKind, 'forbidden')
    assert.equal(seen.problem, 'A live call can only be opened from DroverHand itself.')
    assert.equal(seen.audio.microphone, 'closed')
    assert.equal(harness.microphone.opens, 0)
    assert.equal(harness.speaker.opens, 0)
    assert.equal(harness.sockets.length, 0)
})

test('a browser probe keeps the cookie session and does not send a bearer', async () => {
    const harness = callFor({
        mode: 'browser',
        bearer: () => null,
        status: 404,
        title: 'That conversation is not one you can read.',
    })
    await harness.call.start()
    const init = harness.fetches[0].init
    assert.equal(init.credentials, 'include')
    assert.equal(init.headers.get('Authorization'), null)
    assert.equal(init.headers.get('Cookie'), null)
    assert.equal(init.headers.get('X-XSRF-TOKEN'), null)
    assert.equal(harness.call.view().refusalKind, 'not-found')
})

test('a device without a bearer sends its cookie and still does not send Origin', async () => {
    const harness = callFor({
        bearer: () => null,
        cookie: () => 'session=device',
        status: 409,
        title: 'The bot is still working in this conversation. Call when it has finished.',
    })
    await harness.call.start()
    assert.equal(harness.fetches[0].init.headers.get('Cookie'), 'session=device')
    assert.equal(harness.fetches[0].init.headers.get('Authorization'), null)
    assert.equal(harness.fetches[0].init.headers.get('Origin'), null)
    assert.equal(harness.call.view().refusalKind, 'not-ready')
    assert.equal(harness.microphone.opens, 0)
})

test('mute before the probe does not refuse the call', async () => {
    const harness = callFor({ status: 403, title: 'A live call can only be opened from DroverHand itself.' })
    harness.call.mute(true)
    harness.call.advance(1000)
    await harness.call.start()
    assert.equal(harness.fetches.length, 1)
    assert.equal(harness.call.view().phase, 'not-started')
    assert.equal(harness.call.view().refusalKind, 'forbidden')
    assert.equal(harness.microphone.opens, 0)
})

test('a scope that changed before the probe opens nothing', async () => {
    const harness = callFor({ current: () => false })
    await assert.rejects(harness.call.start(), /another space/)
    assert.equal(harness.fetches.length, 0)
    assert.equal(harness.microphone.opens, 0)
    assert.equal(harness.speaker.opens, 0)
    assert.equal(harness.call.view().phase, 'idle')
})

test('a scope that changes during the probe does not open the socket', async () => {
    let current = true
    const harness = callFor({
        current: () => current,
        fetch: async () => {
            current = false
            return jsonResponse(426, 'Open a live call as a WebSocket.')
        },
    })
    await harness.call.start()
    assert.equal(harness.sockets.length, 0)
    assert.equal(harness.call.view().phase, 'idle')
    assert.equal(harness.call.view().problem, 'This request belongs to another space.')
    assert.equal(harness.microphone.opens, 0)
})

test('sameCallScope follows the signed-in space and thread', () => {
    const session = {
        origin: 'http://127.0.0.1:9',
        spaceId: sampleSpaceId,
        generation: 3,
        person: { userId: accountId, email: 'ada@example.com' },
    }
    const captured = {
        origin: session.origin,
        spaceId: sampleSpaceId,
        threadId: sampleThreadId,
        accountId,
        generation: 3,
    }
    assert.equal(sameCallScope(session, captured, sampleThreadId), true)
    assert.equal(sameCallScope(session, { ...captured, accountId: 'ada@example.com' }, sampleThreadId), true)
    assert.equal(sameCallScope(session, captured, '00000000-0000-4000-8000-000000000099'), false)
    assert.equal(sameCallScope({ ...session, generation: 4 }, captured, sampleThreadId), false)
    assert.equal(sameCallScope({ ...session, spaceId: '00000000-0000-4000-8000-000000000099' }, captured, sampleThreadId), false)
    assert.equal(sameCallScope({ ...session, person: null }, captured, sampleThreadId), false)
})

test('a microphone denied while opening is not an authorization failure', async () => {
    const harness = callFor({
        availability: 'ok',
        head: 'android',
    })
    harness.microphone.open = async () => 'permission'
    const pending = harness.call.start()
    await harness.call.whenProbed
    harness.accept()
    await pending
    const socket = harness.sockets[0]
    await socket.deliver(JSON.stringify({ type: 'ready', model: 'fixture-live', voice: 'fixture-voice' }))
    const seen = harness.call.view()
    assert.equal(seen.authorization, 'upgrade')
    assert.equal(seen.phase, 'not-started')
    assert.match(seen.problem, /Android's settings/)
    assert.equal(seen.audio.microphone, 'closed')
    assert.equal(seen.audio.playback, 'closed')
    assert.equal(harness.speaker.isOpen, false)
})

test('a missing microphone and a failed microphone use their own sentences', async () => {
    for (const [availability, head, sentence] of [
        ['missing', 'apple', 'This device has no microphone DroverHand can use. Connect one and try again.'],
        ['failed', 'desktop', 'The microphone stopped working. Check it and try again.'],
        [
            'permission',
            'browser',
            "DroverHand is not allowed to use the microphone. Allow it for this site in the browser's site settings, then try again.",
        ],
    ]) {
        const harness = callFor({ availability, head })
        const pending = harness.call.start()
        await harness.call.whenProbed
        harness.accept()
        await pending
        await harness.sockets[0].deliver(JSON.stringify({ type: 'ready', model: 'fixture-live', voice: 'fixture-voice' }))
        assert.equal(harness.call.view().problem, sentence)
        assert.equal(harness.call.view().authorization, 'upgrade')
        assert.equal(harness.microphone.opens, 0)
    }
})

test('close after ready sends hangup and releases the devices', async () => {
    const harness = callFor({})
    const pending = harness.call.start()
    await harness.call.whenProbed
    harness.accept()
    await pending
    const socket = harness.sockets[0]
    await socket.deliver(JSON.stringify({ type: 'ready', model: 'fixture-live', voice: 'fixture-voice' }))
    harness.microphone.onPcm(pcm('0100'))
    assert.equal(socket.sent.length, 1)
    socket.sent.length = 0
    harness.call.close()
    assert.deepEqual(socket.sent, ['{"type":"hangup"}'])
    const seen = harness.call.view()
    assert.equal(seen.phase, 'ended')
    assert.equal(seen.endReason, 'hung_up')
    assert.equal(seen.audio.microphone, 'closed')
    assert.equal(seen.audio.playback, 'closed')
    assert.equal(harness.microphone.isOpen, false)
    assert.equal(harness.speaker.isOpen, false)
    harness.microphone.onPcm(pcm('0200'))
    assert.equal(socket.sent.length, 1)
})

test('an inbound frame larger than 1 MB ends the call and sends no hangup', async () => {
    const harness = callFor({})
    const pending = harness.call.start()
    await harness.call.whenProbed
    harness.accept()
    await pending
    const socket = harness.sockets[0]
    await socket.deliver(new Uint8Array(limits.maxInboundFrameBytes + 1))
    const seen = harness.call.view()
    assert.equal(seen.phase, 'ended')
    assert.equal(seen.endReason, 'server')
    assert.equal(seen.outbound.length, 0)
    assert.equal(socket.sent.length, 0)
    assert.equal(harness.microphone.isOpen, false)
    assert.equal(harness.speaker.isOpen, false)
})

test('browserCallSocket forwards text and binary after open', async () => {
    const previous = globalThis.WebSocket
    let instance = null
    class FakeSocket {
        constructor(url) {
            this.url = url
            this.binaryType = ''
            this.sent = []
            instance = this
            queueMicrotask(() => this.onopen?.())
        }
        send(data) {
            this.sent.push(data)
        }
        close() {
            this.onclose?.()
        }
    }
    globalThis.WebSocket = FakeSocket
    try {
        const opened = browserCallSocket('ws://127.0.0.1/api/spaces/a/threads/b/call?vf=bin&va=1')
        const socket = await opened
        let text = null
        let binary = null
        let closed = false
        socket.subscribe({
            message(data) {
                if (typeof data === 'string') text = data
                else binary = data
            },
            close() {
                closed = true
            },
        })
        instance.onmessage({ data: '{"type":"ready"}' })
        instance.onmessage({ data: new Uint8Array([1, 0]).buffer })
        socket.send('{"type":"hangup"}')
        socket.send(Uint8Array.from([2, 0]))
        assert.equal(text, '{"type":"ready"}')
        assert.equal(Buffer.from(binary).toString('hex'), '0100')
        assert.equal(instance.sent[0], '{"type":"hangup"}')
        assert.equal(Buffer.from(instance.sent[1]).toString('hex'), '0200')
        assert.equal(instance.binaryType, 'arraybuffer')
        instance.onmessage({ data: 'close' })
        assert.equal(text, 'close')
        assert.equal(closed, false)
        socket.close()
        assert.equal(closed, true)
    } finally {
        if (previous) globalThis.WebSocket = previous
        else delete globalThis.WebSocket
    }
})

for (const head of ['android', 'apple', 'browser', 'desktop']) {
    test(`clock ticks while the ${head} devices open do not close them`, async () => {
        const { call, microphone, speaker, socket } = heldCall(head)
        const pending = call.start()
        await speaker.opening.promise
        for (let tick = 0; tick < 4; tick += 1) call.advance(250)
        assert.equal(speaker.closes, 0)
        speaker.release.resolve()
        await pending
        assert.equal(call.view().audio.playback, 'open')

        const ready = socket.deliver(JSON.stringify({ type: 'ready', model: 'fixture-live', voice: 'fixture-voice' }))
        await microphone.opening.promise
        for (let tick = 0; tick < 4; tick += 1) call.advance(250)
        assert.equal(microphone.closes, 0)
        microphone.release.resolve()
        await ready
        assert.equal(call.view().audio.microphone, 'open')

        call.close()
        assert.ok(speaker.closes > 0)
        assert.ok(microphone.closes > 0)
    })
}

test('hanging up while the loudspeaker opens closes it after the open finishes', async () => {
    const { call, microphone, speaker } = heldCall('android')
    const pending = call.start()
    await speaker.opening.promise
    call.advance(250)
    call.hangup()
    const closes = speaker.closes
    assert.ok(closes > 0)
    speaker.release.resolve()
    await pending
    assert.ok(speaker.closes > closes)
    assert.ok(microphone.closes > 0)
    assert.equal(call.view().phase, 'idle')
})

function heldPort() {
    return {
        opening: deferred(),
        release: deferred(),
        closes: 0,
        open() {
            this.opening.resolve()
            return this.release.promise
        },
        close() {
            this.closes += 1
        },
    }
}

function heldCall(head) {
    const microphone = Object.assign(heldPort(), { availability: 'ok' })
    const speaker = Object.assign(heldPort(), {
        cancelsEcho: true,
        enqueue() {},
        flush() {},
        playedMs: () => 0,
    })
    const socket = fakeSocket()
    const call = createLiveCall({
        scope: {
            origin: 'http://127.0.0.1:9',
            accountId,
            spaceId: sampleSpaceId,
            threadId: sampleThreadId,
            mode: 'device',
            head,
            bearer: () => 'fixture-token',
            cookie: () => null,
            current: () => true,
        },
        fetch: async () => jsonResponse(426, null),
        connect: async () => socket,
        microphone,
        speaker,
        avatar: fakeAvatar({}),
    })
    return { call, microphone, speaker, socket }
}
