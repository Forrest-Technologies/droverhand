import assert from 'node:assert/strict'
import test from 'node:test'
import { createAndroidCallPorts, bindAndroidVoiceNative } from '../src/call/androidPorts.ts'
import { createAppleCallPorts, bindAppleMediaNative, bytesToBase64 } from '../src/call/applePorts.ts'
import { createAndroidRecorder, createAppleRecorder } from '../src/nativeRecorder.ts'
import { recordingDefaultMaxDurationMs, recordingMaxDurationMs } from '../src/recording.ts'
import { createSession } from '../src/session.ts'
import { transcribeRecordingOf } from '../src/speech.ts'

const tick = () => new Promise((resolve) => setImmediate(resolve))

function deferred() {
    let resolve
    let reject
    const promise = new Promise((yes, no) => {
        resolve = yes
        reject = no
    })
    return { promise, resolve, reject }
}

/**
 * A synthetic native module with each platform's open and close behaviour. `gates` holds back an
 * answer: the engine changes when the gate resolves, as a queued native call would.
 */
function fakeModule(platform) {
    const state = { microphone: false, speaker: false, permission: 'ok', opened: 'ok' }
    const calls = []
    const gates = {}
    const listeners = new Map()
    const emitter = {
        addListener(event, listener) {
            const set = listeners.get(event) ?? new Set()
            listeners.set(event, set.add(listener))
            return { remove: () => set.delete(listener) }
        },
    }
    const emit = (event, body) => listeners.get(event)?.forEach((listener) => listener(body))
    const prefix = platform === 'apple' ? 'droverMedia' : 'droverVoice'
    const snapshot = () => ({
        availability: state.permission,
        microphoneOpen: state.microphone,
        speakerOpen: state.speaker,
    })
    const module = {
        snapshot: platform === 'apple' ? snapshot : async () => snapshot(),
        async requestMicrophone() {
            calls.push('request')
            await gates.request?.promise
            return state.permission
        },
        async openMicrophone() {
            calls.push('open')
            await gates.open?.promise
            if (state.opened === 'ok') {
                state.microphone = true
                if (platform === 'apple') state.speaker = true
            }
            return state.opened
        },
        async openSpeaker() {
            state.speaker = true
        },
        closeMicrophone() {
            calls.push('closeMicrophone')
            state.microphone = false
        },
        closeSpeaker() {
            calls.push('closeSpeaker')
            state.speaker = false
        },
    }
    return {
        module,
        emitter,
        state,
        calls,
        gates,
        hear: (bytes) => emit(`${prefix}Capture`, bytesToBase64(Uint8Array.from(bytes))),
        interrupt: (began) => emit(`${prefix}Interruption`, { began, canResume: !began }),
        listening: () => [...listeners.values()].reduce((sum, set) => sum + set.size, 0),
    }
}

const platforms = {
    apple: {
        bind: bindAppleMediaNative,
        recorder: createAppleRecorder,
        callPorts: (native) => createAppleCallPorts(native, { offersVideo: false, policyAllowsAvatar: false }),
    },
    android: {
        bind: bindAndroidVoiceNative,
        recorder: createAndroidRecorder,
        callPorts: (native) => createAndroidCallPorts(native, { requestPermission: true }),
    },
}

function setup(platform, host, liveSession) {
    const fake = fakeModule(platform)
    const native = platforms[platform].bind(fake.module, fake.emitter)
    const resets = new Set()
    const session = {
        onReset(listener) {
            resets.add(listener)
            return () => resets.delete(listener)
        },
    }
    const recorder = platforms[platform].recorder(liveSession ?? session, native, host)
    const reset = () => resets.forEach((listener) => listener())
    const closed = () => !fake.state.microphone && !fake.state.speaker && fake.listening() === 0
    return { ...fake, native, recorder, resets, reset, closed }
}

function both(name, run) {
    for (const platform of Object.keys(platforms)) {
        test(`${platform}: ${name}`, (t) => run(platform, t))
    }
}

both('nothing prompts until start, and stop returns a WAV ready to transcribe', async (platform) => {
    const media = setup(platform)
    assert.equal(media.recorder.available(), true)
    assert.deepEqual(media.calls, [])
    assert.equal(media.listening(), 0)

    const recording = await media.recorder.start()
    assert.equal(media.state.microphone, true)
    media.hear([1, 0, 2, 0])
    media.hear([3, 0])
    const stopping = recording.stop()
    assert.equal(recording.stop(), stopping)
    const clip = await stopping
    assert.equal(await recording.done, clip)
    assert.ok(media.closed())
    assert.equal(media.resets.size, 0)
    assert.equal(clip.limitReached, false)
    assert.equal(transcribeRecordingOf({ ...clip }).contentType, 'audio/wav')

    const wav = Buffer.from(clip.audio)
    assert.equal(wav.toString('ascii', 0, 4), 'RIFF')
    assert.equal(wav.readUInt32LE(4), wav.length - 8)
    assert.equal(wav.toString('ascii', 8, 16), 'WAVEfmt ')
    assert.deepEqual(
        [wav.readUInt32LE(16), wav.readUInt16LE(20), wav.readUInt16LE(22), wav.readUInt32LE(24)],
        [16, 1, 1, 24000],
    )
    assert.deepEqual([wav.readUInt32LE(28), wav.readUInt16LE(32), wav.readUInt16LE(34)], [48000, 2, 16])
    assert.equal(wav.toString('ascii', 36, 40), 'data')
    assert.equal(wav.readUInt32LE(40), 6)
    assert.deepEqual([...wav.subarray(44)], [1, 0, 2, 0, 3, 0])

    media.hear([9, 0])
    assert.equal(clip.audio.byteLength, 50)
})

both('a second start is refused without disturbing the first', async (platform) => {
    const media = setup(platform)
    const starting = media.recorder.start()
    await assert.rejects(media.recorder.start(), /already in progress/)
    const recording = await starting
    const other = platforms[platform].recorder({ onReset: () => () => {} }, media.native)
    await assert.rejects(other.start(), /microphone is in use/)
    media.hear([1, 0])
    assert.equal((await recording.stop()).audio.byteLength, 46)
})

both('a host without the module never touches it', async (platform) => {
    const media = setup(platform, { available: false })
    assert.equal(media.recorder.available(), false)
    await assert.rejects(media.recorder.start(), /cannot record audio/)
    assert.deepEqual(media.calls, [])
})

both('refusals are clear, release the engine, and allow another try', async (platform) => {
    for (const [change, message] of [
        [(media) => (media.state.permission = 'permission'), 'Allow the microphone to record.'],
        [(media) => (media.state.permission = 'missing'), 'No microphone was found.'],
        [(media) => (media.state.opened = 'failed'), 'The microphone could not be opened.'],
        [
            (media) => (media.module.openMicrophone = () => Promise.reject(new Error('vendor detail'))),
            'The microphone could not be opened.',
        ],
        [
            (media) => (media.module.requestMicrophone = () => Promise.reject(new Error('vendor detail'))),
            'The microphone could not be opened.',
        ],
    ]) {
        const media = setup(platform)
        change(media)
        await assert.rejects(media.recorder.start(), { message })
        await assert.rejects(media.recorder.start(), { message })
        assert.ok(media.closed())
        assert.equal(media.resets.size, 0)
    }
})

both('an engine someone else has open is neither taken nor closed', async (platform) => {
    for (const part of ['microphone', 'speaker']) {
        const media = setup(platform)
        media.state[part] = true
        await assert.rejects(media.recorder.start(), /microphone is in use/)
        assert.deepEqual(media.calls, [])
        assert.equal(media.state[part], true)
    }
})

both('cancel, reset and dispose while permission is pending never open the microphone', async (platform) => {
    for (const end of [(m) => m.recorder.cancel(), (m) => m.reset(), (m) => m.recorder.dispose()]) {
        const media = setup(platform)
        media.gates.request = deferred()
        const starting = media.recorder.start()
        await tick()
        end(media)
        await assert.rejects(starting, { name: 'AbortError' })
        media.gates.request.resolve()
        await tick()
        assert.deepEqual(media.calls, ['request'])
        assert.ok(media.closed())
        assert.equal(media.resets.size, 0)
    }
})

both('a microphone that opens late is closed again', async (platform) => {
    for (const end of [(m) => m.recorder.cancel(), (m) => m.reset(), (m) => m.recorder.dispose()]) {
        const media = setup(platform)
        media.gates.open = deferred()
        const starting = media.recorder.start()
        await tick()
        end(media)
        await assert.rejects(starting, { name: 'AbortError' })
        media.gates.open.resolve()
        await tick()
        assert.ok(media.closed())
        assert.equal(media.resets.size, 0)
    }
})

both('a new attempt waits for a cancelled one, whose late close cannot reach it', async (platform) => {
    const media = setup(platform)
    const gate = deferred()
    media.gates.open = gate
    const first = media.recorder.start()
    await tick()
    media.recorder.cancel()
    await assert.rejects(first, { name: 'AbortError' })
    delete media.gates.open
    const second = media.recorder.start()
    await tick()
    assert.equal(media.calls.filter((call) => call === 'open').length, 1)
    gate.resolve()
    const recording = await second
    assert.equal(media.state.microphone, true)
    media.hear([4, 0])
    assert.equal((await recording.stop()).audio.byteLength, 46)
    assert.ok(media.closed())
})

both('cancel, reset and dispose discard a running recording', async (platform) => {
    for (const end of [(m) => m.recorder.cancel(), (m) => m.reset(), (m) => m.recorder.dispose()]) {
        const media = setup(platform)
        const recording = await media.recorder.start()
        media.hear([1, 0])
        end(media)
        await assert.rejects(recording.done, { name: 'AbortError' })
        await assert.rejects(recording.stop(), { name: 'AbortError' })
        assert.ok(media.closed())
        assert.equal(media.resets.size, 0)
    }
})

both('the session keeps capture in one space and discards it on switch or sign-out', async (platform) => {
    const account = 'sample@example.test'
    const session = createSession({
        mode: 'browser',
        pageOrigin: 'https://app.example.test',
        fetch: async (url) => {
            if (new URL(url).pathname !== '/api/session') return new Response(null, { status: 204 })
            return Response.json({
                userId: 'sample', email: account, displayName: 'Sample',
                spaces: ['first', 'second'].map((id) => ({ id, kind: 'team', name: id, slug: id, role: 'member' })),
            })
        },
    })
    await session.restore()
    session.useSpace(account, 'first')
    const media = setup(platform, {}, session)
    const first = await media.recorder.start()
    session.useSpace(account, 'second')
    await assert.rejects(first.done, { name: 'AbortError' })
    assert.ok(media.closed())

    const second = await media.recorder.start()
    const discarded = assert.rejects(second.done, { name: 'AbortError' })
    await session.signOut()
    await discarded
    assert.ok(media.closed())
})

both('an interruption discards the recording rather than returning part of it', async (platform) => {
    const media = setup(platform)
    const recording = await media.recorder.start()
    media.hear([1, 0])
    media.interrupt(false)
    assert.equal(media.state.microphone, true)
    media.interrupt(true)
    await assert.rejects(recording.done, /recording was interrupted/)
    assert.ok(media.closed())
})

// The Android engine reports a failed microphone read as { began: true, canResume: false }.

test('android: a failed microphone read never comes back as a shorter clip', async () => {
    const media = setup('android')
    const recording = await media.recorder.start()
    media.hear([1, 0])
    media.interrupt(true)
    await assert.rejects(recording.done, /recording was interrupted/)
    await assert.rejects(recording.stop(), /recording was interrupted/)
    assert.ok(media.closed())
    assert.equal(media.resets.size, 0)
})

test('android: a read that fails as the microphone opens ends the start', async () => {
    const media = setup('android')
    media.gates.open = deferred()
    const starting = media.recorder.start()
    await tick()
    media.interrupt(true)
    await assert.rejects(starting, /recording was interrupted/)
    media.gates.open.resolve()
    await tick()
    assert.ok(media.closed())
})

test('android: a late failure changes neither a stopped clip nor the next recording', async () => {
    const media = setup('android')
    const first = await media.recorder.start()
    media.hear([1, 0])
    const clip = await first.stop()
    media.interrupt(true)
    assert.equal(await first.done, clip)

    media.gates.request = deferred()
    const starting = media.recorder.start()
    await tick()
    media.interrupt(true)
    media.gates.request.resolve()
    const second = await starting
    media.hear([2, 0])
    assert.equal((await second.stop()).audio.byteLength, 46)
})

test('android: a failed microphone read leaves a live call playing', async () => {
    const media = setup('android')
    const ports = await platforms.android.callPorts(media.native)
    await ports.speaker.open()
    await ports.microphone.open(() => {})
    media.interrupt(true)
    assert.equal(media.state.speaker, true)
    assert.deepEqual(media.calls.filter((call) => call.startsWith('close')), [])
    ports.close()
    assert.ok(media.closed())
})

both('a call waits for a pending dictation permission or microphone open to settle', async (platform) => {
    for (const stage of ['request', 'open']) {
        const media = setup(platform)
        const gate = deferred()
        media.gates[stage] = gate
        const starting = media.recorder.start()
        await tick()
        delete media.gates[stage]
        const calling = platforms[platform].callPorts(media.native)
        await assert.rejects(starting, /A call started/)
        await tick()
        const requests = media.calls.filter((call) => call === 'request').length
        gate.resolve()
        const ports = await calling
        try {
            assert.equal(requests, 1, 'permission requests must not overlap')
            assert.equal(media.state.microphone, false)
            await ports.microphone.open(() => {})
            assert.equal(media.state.microphone, true)
        } finally {
            ports.close()
        }
    }
})

both('a call ends the recording, and holds the engine until its ports close', async (platform) => {
    const media = setup(platform)
    const recording = await media.recorder.start()
    const ports = await platforms[platform].callPorts(media.native)
    await assert.rejects(recording.done, /A call started/)
    assert.equal(media.state.microphone, false)
    assert.equal(media.state.speaker, false)

    // The call has opened nothing yet, and still keeps dictation out.
    await assert.rejects(media.recorder.start(), /microphone is in use/)
    ports.close()

    const next = await media.recorder.start()
    const before = media.calls.length
    ports.close()
    assert.equal(media.calls.length, before, 'closing the ports again leaves the recording alone')
    media.hear([1, 0])
    await next.stop()
})

both('a call that cannot make its ports lets the engine go', async (platform) => {
    const media = setup(platform)
    const request = media.module.requestMicrophone
    media.module.requestMicrophone = () => Promise.reject(new Error('busy'))
    await assert.rejects(platforms[platform].callPorts(media.native))
    media.module.requestMicrophone = request
    await media.recorder.start()
    media.recorder.cancel()
})

both('the byte bound counts the WAV header', async (platform) => {
    const media = setup(platform, { maxBytes: 48 })
    const exact = await media.recorder.start()
    media.hear([1, 0])
    media.hear([2, 0])
    assert.equal((await exact.stop()).audio.byteLength, 48)

    const over = await media.recorder.start()
    media.hear([1, 0])
    media.hear([2, 0])
    media.hear([3, 0])
    await assert.rejects(over.done, { status: 413, message: 'A recording may be at most 48 bytes.' })
    assert.ok(media.closed())
})

both('the time bound stops the recording and keeps the audio', async (platform, t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    for (const [asked, bound] of [
        [undefined, recordingDefaultMaxDurationMs],
        [2000, 2000],
        [Number.MAX_SAFE_INTEGER, recordingMaxDurationMs],
    ]) {
        const media = setup(platform, { maxDurationMs: asked })
        const recording = await media.recorder.start()
        media.hear([1, 0])
        t.mock.timers.tick(bound - 1)
        assert.equal(media.state.microphone, true)
        t.mock.timers.tick(1)
        assert.equal((await recording.done).limitReached, true)
        assert.ok(media.closed())
    }
})

both('silence from the device is reported, and bad limits are refused', async (platform) => {
    const media = setup(platform)
    const recording = await media.recorder.start()
    await assert.rejects(recording.stop(), { message: 'Nothing was recorded. Try again.' })
    assert.ok(media.closed())
    for (const value of [0, -1, 1.5, Number.NaN]) {
        assert.throws(() => setup(platform, { maxBytes: value }), /limit could not be read/)
        assert.throws(() => setup(platform, { maxDurationMs: value }), /limit could not be read/)
    }
})
