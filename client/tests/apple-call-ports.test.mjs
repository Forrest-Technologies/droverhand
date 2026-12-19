import assert from 'node:assert/strict'
import test from 'node:test'
import { createLiveCall } from '../src/call/index.ts'
import {
    bindAppleMediaNative,
    bytesToBase64,
    createAppleCallPorts,
} from '../src/call/applePorts.ts'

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
    const native = {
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
            state.flushes = (state.flushes ?? 0) + 1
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
            state.lastJpeg = jpegBase64
            return state.decodeOk !== false
        },
        async requestMicrophone() {
            state.requests += 1
            if (state.availability === 'permission' && state.grantOnRequest) state.availability = 'ok'
            return state.availability
        },
        async openSpeaker() {
            if (state.speakerFails) throw new Error('speaker')
            state.speakerOpen = true
        },
        async openMicrophone() {
            if (state.openAvailability) return state.openAvailability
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
    return native
}

test('prepare asks for the microphone and maps a refusal', async () => {
    const native = fakeNative({ availability: 'permission' })
    const ports = await createAppleCallPorts(native, { offersVideo: true, policyAllowsAvatar: true })
    assert.equal(native.state.requests, 1)
    assert.equal(ports.microphone.availability, 'permission')
    ports.close()
})

test('a missing microphone stays missing and never opens capture', async () => {
    const native = fakeNative({ availability: 'missing' })
    const ports = await createAppleCallPorts(native, {
        offersVideo: false,
        policyAllowsAvatar: false,
        requestPermission: false,
    })
    const opened = await ports.microphone.open(() => {})
    assert.equal(ports.microphone.availability, 'missing')
    assert.equal(opened, 'missing')
    assert.equal(native.state.microphoneOpen, false)
    ports.close()
})

test('speaker enqueue, playedMs, flush and close stay idempotent', async () => {
    const native = fakeNative()
    const ports = await createAppleCallPorts(native, { offersVideo: false, policyAllowsAvatar: true })
    await ports.speaker.open()
    ports.speaker.enqueue(pcm([1, 0, 2, 0]))
    assert.equal(native.state.queued.length, 1)
    native.state.playedMs = 40
    assert.equal(ports.speaker.playedMs(), 40)
    ports.speaker.flush()
    assert.equal(native.state.queued.length, 0)
    ports.speaker.close()
    ports.speaker.close()
    ports.microphone.close()
    ports.microphone.close()
    assert.equal(native.state.speakerOpen, false)
    ports.close()
})

test('hardware interruption is recorded and playback can flush from the session', async () => {
    const native = fakeNative()
    const ports = await createAppleCallPorts(native, { offersVideo: false, policyAllowsAvatar: true })
    await ports.speaker.open()
    ports.speaker.enqueue(pcm([3, 0]))
    native.emit({ type: 'interruption', began: true, canResume: false })
    assert.equal(ports.speaker.interrupted, true)
    ports.speaker.flush()
    assert.equal(native.state.queued.length, 0)
    native.emit({ type: 'interruption', began: false, canResume: true })
    assert.equal(ports.speaker.interrupted, false)
    ports.close()
})

test('captured PCM reaches the microphone callback only while open', async () => {
    const native = fakeNative()
    const ports = await createAppleCallPorts(native, { offersVideo: false, policyAllowsAvatar: true })
    const heard = []
    await ports.microphone.open((chunk) => heard.push(chunk))
    native.emit({ type: 'capture', pcm: pcm([9, 0, 8, 0]) })
    ports.microphone.close()
    native.emit({ type: 'capture', pcm: pcm([7, 0]) })
    assert.equal(heard.length, 1)
    assert.deepEqual([...heard[0]], [9, 0, 8, 0])
    ports.close()
})

test('reduced motion withholds the live face and keeps a still picture', async () => {
    const native = fakeNative({ reducedMotion: true, narrow: false })
    const ports = await createAppleCallPorts(native, { offersVideo: true, policyAllowsAvatar: true })
    assert.equal(ports.avatar.reducedMotion, true)
    assert.equal(ports.avatar.offersVideo, false)
    assert.equal(ports.avatar.narrow, false)
    ports.avatar.showLive(pcm([0xff, 0xd8, 0xff]), { answer: 1, audioMs: 20 })
    assert.equal(ports.avatar.face, 'still')
    assert.equal(native.state.lastJpeg, undefined)
    ports.avatar.showStalled()
    assert.equal(ports.avatar.face, 'stalled')
    ports.close()
})

test('a decoded JPEG is handed to the native display store', async () => {
    const native = fakeNative({ reducedMotion: false })
    const ports = await createAppleCallPorts(native, { offersVideo: true, policyAllowsAvatar: true })
    const jpeg = pcm([0xff, 0xd8, 0xff, 0xd9])
    ports.avatar.showLive(jpeg, { answer: 2, audioMs: 80 })
    assert.equal(ports.avatar.face, 'live')
    assert.equal(native.state.lastJpeg, bytesToBase64(jpeg))
    native.state.decodeOk = false
    ports.avatar.showLive(jpeg, { answer: 2, audioMs: 90 })
    assert.equal(ports.avatar.face, 'still')
    ports.close()
})

test('echo cancellation off is reported before the shared session starts', async () => {
    const native = fakeNative({ cancelsEcho: false })
    const ports = await createAppleCallPorts(native, { offersVideo: false, policyAllowsAvatar: true })
    assert.equal(ports.speaker.cancelsEcho, false)
    ports.close()
})

test('bindAppleMediaNative reads the React Native module shape', () => {
    const module = {
        snapshot: () => ({ availability: 'ok', cancelsEcho: true, reducedMotion: false, narrow: true, playedMs: 12 }),
        playedMs: () => 12,
        enqueue() {},
        flush() {},
        closeSpeaker() {},
        closeMicrophone() {},
        showStill() {},
        showStalled() {},
        showLive: () => true,
        requestMicrophone: async () => 'ok',
        openSpeaker: async () => {},
        openMicrophone: async () => 'ok',
    }
    const native = bindAppleMediaNative(module)
    assert.equal(native.snapshot().playedMs, 12)
    assert.equal(native.showLive('qq==', 1, 2), true)
    const missing = bindAppleMediaNative(undefined)
    assert.equal(missing.snapshot().availability, 'failed')
    assert.equal(missing.snapshot().reducedMotion, true)
})

test('a refused Apple microphone leaves the probe as an upgrade', async () => {
    const native = fakeNative({ availability: 'permission' })
    const ports = await createAppleCallPorts(native, {
        offersVideo: false,
        policyAllowsAvatar: true,
        requestPermission: false,
    })
    const call = createLiveCall({
        scope: {
            origin: 'https://drover.example',
            accountId: '00000000-0000-4000-8000-0000000000aa',
            spaceId: '00000000-0000-4000-8000-000000000001',
            threadId: '00000000-0000-4000-8000-000000000002',
            mode: 'device',
            head: 'apple',
            bearer: () => 'token',
            cookie: () => null,
            current: () => true,
        },
        fetch: async () => ({
            status: 426,
            headers: { get: () => null },
            text: async () => '',
        }),
        connect: async () => ({
            send() {},
            close() {},
            subscribe(listener) {
                queueMicrotask(() => listener.message(JSON.stringify({ type: 'ready', model: 'm', voice: 'v' })))
            },
        }),
        microphone: ports.microphone,
        speaker: ports.speaker,
        avatar: ports.avatar,
    })
    await call.start()
    const view = call.view()
    assert.equal(view.authorization, 'upgrade')
    assert.match(view.problem ?? '', /Privacy and Microphone/)
    call.close()
    ports.close()
})
