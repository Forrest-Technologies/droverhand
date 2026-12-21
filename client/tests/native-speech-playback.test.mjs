// Offline: synthetic bytes and a simulated native engine behind the real bindings. No audio device.
import assert from 'node:assert/strict'
import test from 'node:test'
import { createAndroidCall } from '../src/androidCall.ts'
import { createAppleCall } from '../src/appleCall.ts'
import { bindAndroidVoiceNative } from '../src/call/androidVoice.ts'
import { bindAppleMediaNative } from '../src/call/appleMedia.ts'
import {
    createAndroidSpeechPlayback,
    createAppleSpeechPlayback,
} from '../src/nativeSpeechPlayback.ts'
import { holdAudioForCall } from '../src/call/audioHold.ts'
import { createAppleRecorder, createAndroidRecorder } from '../src/nativeRecorder.ts'
import { createSession, memoryStore } from '../src/session.ts'

const bytesPerMs = 48

/** `speakText` PCM of this length. The pattern shows a lost, repeated or reordered piece. */
function clip(milliseconds, extra = {}) {
    const audio = new Uint8Array(milliseconds * bytesPerMs)
    for (let index = 0; index < audio.length; index += 1) audio[index] = (index % 251) + 1
    return { format: 'pcm', contentType: 'audio/pcm', audio, ...extra }
}

const ready = (value) => async () => value

function deferred() {
    let resolve
    const promise = new Promise((done) => {
        resolve = done
    })
    return { promise, resolve }
}

async function settle() {
    for (let turn = 0; turn < 5; turn += 1) await new Promise((resolve) => setImmediate(resolve))
}

function fakeSession() {
    const listeners = new Set()
    return {
        onReset(listener) {
            listeners.add(listener)
            return () => listeners.delete(listener)
        },
        reset() {
            for (const listener of [...listeners]) listener()
        },
        get listeners() {
            return listeners.size
        },
    }
}

/**
 * One simulated audio engine and clock. `head` picks the native behaviour that matters:
 * Android restarts its played count at each open, reports it by event, and drops the oldest of
 * more than 400 queued pieces. Apple's count never restarts and it refuses pieces over 256 KiB.
 */
function device(head) {
    const listeners = new Map()
    const emitter = {
        addListener(event, listener) {
            if (!listeners.has(event)) listeners.set(event, new Set())
            listeners.get(event).add(listener)
            return { remove: () => listeners.get(event).delete(listener) }
        },
    }
    const emit = (event, body) => {
        for (const listener of [...(listeners.get(event) ?? [])]) listener(body)
    }
    const state = {
        speakerOpen: false,
        microphoneOpen: false,
        opens: 0,
        closes: 0,
        requests: 0,
        microphoneOpens: 0,
        dropped: 0,
        queue: [],
        written: [],
        playedBytes: head === 'apple' ? 5_000 * bytesPerMs : 0,
        maxAheadBytes: 0,
        maxQueued: 0,
        hold: null,
        failOpen: false,
        stuck: false,
        // Apple reports a sample this long after taking it from the queue.
        latencyMs: 0,
        heard: [],
        starvedBytes: 0,
    }
    const playedMs = () => {
        const delay = state.latencyMs / 50
        const bytes = delay === 0 ? state.playedBytes : (state.heard.at(-1 - delay) ?? state.heard[0])
        return Math.floor((bytes ?? state.playedBytes) / bytesPerMs)
    }
    const module = {
        snapshot() {
            const seen = {
                availability: 'ok',
                cancelsEcho: true,
                speakerOpen: state.speakerOpen,
                microphoneOpen: state.microphoneOpen,
                playedMs: playedMs(),
            }
            return head === 'android' ? Promise.resolve(seen) : seen
        },
        async openSpeaker() {
            state.opens += 1
            if (state.hold) await state.hold.promise
            if (state.failOpen) throw new Error('no speaker')
            if (state.speakerOpen) return
            state.speakerOpen = true
            if (head === 'android') state.playedBytes = 0
        },
        closeSpeaker() {
            state.closes += 1
            state.speakerOpen = false
            state.queue = []
        },
        enqueue(base64) {
            const piece = Buffer.from(base64, 'base64')
            if (!state.speakerOpen || piece.length > 256 * 1024) return
            state.written.push(piece)
            state.queue.push(piece.length)
            if (head === 'android' && state.queue.length > 400) {
                state.queue.shift()
                state.dropped += 1
            }
            state.maxQueued = Math.max(state.maxQueued, state.queue.length)
            state.maxAheadBytes = Math.max(
                state.maxAheadBytes,
                state.queue.reduce((sum, size) => sum + size, 0),
            )
        },
        flush() {
            state.queue = []
        },
        async requestMicrophone() {
            state.requests += 1
            await state.permission?.promise
            return 'ok'
        },
        async openMicrophone() {
            state.microphoneOpens += 1
            await state.capture?.promise
            state.microphoneOpen = true
            return 'ok'
        },
        closeMicrophone() {
            state.microphoneOpen = false
        },
        showStill() {},
        showStalled() {},
        showLive: () => true,
        async decodeSpeech(_audioBase64, contentType) {
            state.decodes = (state.decodes ?? 0) + 1
            state.lastDecodeType = contentType
            if (state.decodeHold) await state.decodeHold.promise
            if (state.failDecode) throw new Error('decode')
            return Buffer.from(clip(20).audio).toString('base64')
        },
    }
    if (head === 'apple') module.playedMs = playedMs
    const native =
        head === 'apple' ? bindAppleMediaNative(module, emitter) : bindAndroidVoiceNative(module, emitter)

    const timers = new Set()
    const clock = {
        every(_milliseconds, tick) {
            timers.add(tick)
            return () => timers.delete(tick)
        },
    }
    /** Plays what is queued in real time, ticking the adapter every 50 ms. */
    function run(milliseconds) {
        for (let elapsed = 0; elapsed < milliseconds; elapsed += 50) {
            let room = state.stuck || !state.speakerOpen ? 0 : 50 * bytesPerMs
            while (room > 0 && state.queue.length > 0) {
                const taken = Math.min(room, state.queue[0])
                state.queue[0] -= taken
                room -= taken
                state.playedBytes += taken
                if (state.queue[0] === 0) state.queue.shift()
            }
            if (state.speakerOpen) state.starvedBytes += room
            state.heard.push(state.playedBytes)
            if (head === 'android' && state.speakerOpen) emit('droverVoicePlayed', playedMs())
            for (const tick of [...timers]) tick()
        }
    }
    const session = fakeSession()
    const create = head === 'apple' ? createAppleSpeechPlayback : createAndroidSpeechPlayback
    return {
        state,
        native,
        run,
        session,
        timers,
        playback: create(session, native, { clock }),
        listenerCount: () => [...listeners.values()].reduce((sum, group) => sum + group.size, 0),
        interrupt(began) {
            emit(head === 'apple' ? 'droverMediaInterruption' : 'droverVoiceInterruption', {
                began,
                canResume: true,
            })
        },
    }
}

/** Says whether a run has settled, without waiting for it. */
function watch(run) {
    const seen = { end: null, error: null }
    run.done.then(
        (end) => (seen.end = end),
        (error) => (seen.error = error),
    )
    return seen
}

for (const head of ['apple', 'android']) {
    test(`${head}: a long clip is written ahead by at most three seconds and heard to the end`, async () => {
        const audio = device(head)
        // 500 pieces, more than Android queues, so writing it all at once would lose the start.
        const spoken = clip(50_000)
        const seen = watch(audio.playback.play(ready(spoken)))
        await settle()
        assert.equal(audio.state.written.length, 30)

        audio.run(49_950)
        await settle()
        assert.equal(seen.end, null, 'not finished before the last samples are heard')

        audio.run(100)
        await settle()
        assert.equal(seen.end, 'ended')
        assert.equal(audio.state.dropped, 0)
        assert.ok(audio.state.maxQueued <= 30)
        assert.ok(audio.state.maxAheadBytes <= 3_000 * bytesPerMs)
        const written = Buffer.concat(audio.state.written)
        assert.ok(written.subarray(0, spoken.audio.length).equals(Buffer.from(spoken.audio)))
        assert.ok(written.subarray(spoken.audio.length).every((byte) => byte === 0))
        assert.equal(audio.state.speakerOpen, false)
        assert.equal(audio.state.closes, 1)
        assert.equal(audio.timers.size, 0)
        assert.equal(audio.listenerCount(), 0)
        assert.equal(audio.session.listeners, 0)
    })

    test(`${head}: a clip shorter than the device buffer is followed by silence`, async () => {
        const audio = device(head)
        const run = audio.playback.play(ready(clip(20)))
        await settle()
        assert.equal(Buffer.concat(audio.state.written).length, (20 + 500) * bytesPerMs)
        audio.run(50)
        assert.equal(await run.done, 'ended')
        assert.equal(audio.state.requests + audio.state.microphoneOpens, 0)
    })

    test(`${head}: stop silences at once and a stopped run writes nothing more`, async () => {
        const audio = device(head)
        const run = audio.playback.play(ready(clip(5_000)))
        await settle()
        audio.run(200)
        const written = audio.state.written.length
        run.stop()
        assert.equal(audio.state.speakerOpen, false)
        assert.deepEqual(audio.state.queue, [])
        audio.run(1_000)
        assert.equal(await run.done, 'stopped')
        assert.equal(audio.state.written.length, written)
        run.stop()
        audio.playback.stop()
        assert.equal(audio.state.closes, 1)
    })

    test(`${head}: playback and dictation exclude each other even during permission and loading`, async () => {
        const audio = device(head)
        const create = head === 'apple' ? createAppleRecorder : createAndroidRecorder
        const recorder = create(audio.session, audio.native)
        audio.state.permission = deferred()
        const pending = recorder.start()
        await settle()
        assert.equal(audio.state.requests, 1)
        await assert.rejects(audio.playback.play(ready(clip(50))).done, /in use/)
        assert.equal(audio.state.opens, 0)
        recorder.cancel()
        await assert.rejects(pending, { name: 'AbortError' })
        const loading = deferred()
        const run = audio.playback.play(() => loading.promise)
        await assert.rejects(recorder.start(), /in use/)
        loading.resolve(clip(50))
        await settle()
        assert.equal(audio.state.opens, 0)
        audio.state.permission.resolve('ok')
        await settle()
        assert.equal(audio.state.speakerOpen, true)
        audio.run(100)
        assert.equal(await run.done, 'ended')
        recorder.dispose()
    })

    test(`${head}: a call stops playback, refuses new audio, then lets it play again`, async () => {
        const audio = device(head)
        const first = audio.playback.play(ready(clip(5_000)))
        await settle()
        const release = await holdAudioForCall()
        assert.equal(await first.done, 'stopped')
        assert.equal(audio.state.speakerOpen, false)

        let loads = 0
        await assert.rejects(
            audio.playback.play(async () => {
                loads += 1
                return clip(100)
            }).done,
            /A call is using the speaker/,
        )
        assert.equal(loads, 0)
        assert.equal(audio.state.opens, 1)

        release()
        release()
        const again = audio.playback.play(ready(clip(20)))
        await settle()
        audio.run(50)
        assert.equal(await again.done, 'ended')
    })

    test(`${head}: an engine someone else opened is left alone`, async () => {
        for (const held of ['speakerOpen', 'microphoneOpen']) {
            const audio = device(head)
            audio.state[held] = true
            await assert.rejects(audio.playback.play(ready(clip(100))).done, /in use/)
            assert.equal(audio.state.opens, 0)
            assert.equal(audio.state.closes, 0)
            assert.equal(audio.state.written.length, 0)
        }
    })

    test(`${head}: an interruption or a stalled speaker fails the run and closes it`, async () => {
        const audio = device(head)
        const cut = assert.rejects(audio.playback.play(ready(clip(5_000))).done, /interrupted/)
        await settle()
        audio.interrupt(true)
        audio.run(50)
        await cut

        audio.state.stuck = true
        const run = audio.playback.play(ready(clip(5_000)))
        const seen = watch(run)
        await settle()
        audio.run(4_900)
        await settle()
        assert.equal(seen.error, null)
        audio.run(200)
        await settle()
        assert.match(seen.error.message, /could not be played/)
        assert.equal(audio.state.speakerOpen, false)
        assert.equal(audio.timers.size, 0)
    })
}

test('apple: a two second output delay neither starves the speaker nor cuts the clip', async () => {
    const audio = device('apple')
    audio.state.latencyMs = 2_000
    audio.state.heard.push(audio.state.playedBytes)
    const spoken = clip(10_000)
    const seen = watch(audio.playback.play(ready(spoken)))
    await settle()
    audio.run(10_000)
    assert.equal(audio.state.starvedBytes, 0)
    audio.run(1_900)
    await settle()
    assert.equal(seen.end, null, 'the last samples are still on their way out')
    audio.run(200)
    await settle()
    assert.equal(seen.end, 'ended')
})

test('encoded or differently shaped audio is refused before the engine is touched', async () => {
    const audio = device('apple')
    const sample = { sampleRateHz: 24000, channels: 1, bitsPerSample: 16 }
    const refused = [
        clip(10, { format: 'opus', contentType: 'audio/ogg; codecs=opus' }),
        clip(10, { ...sample, sampleRateHz: 48000 }),
        clip(10, { ...sample, channels: 2 }),
        clip(10, { ...sample, bitsPerSample: 24 }),
    ]
    for (const value of refused) {
        await assert.rejects(audio.playback.play(ready(value)).done, /cannot play this kind of audio/)
    }
    for (const bytes of [new Uint8Array(0), new Uint8Array(3)]) {
        await assert.rejects(
            audio.playback.play(ready(clip(0, { audio: bytes }))).done,
            /could not be played/,
        )
    }
    assert.equal(audio.state.opens, 0)
    assert.equal(audio.state.decodes ?? 0, 0)

    const live = audio.playback.play(ready(clip(20, sample)))
    await settle()
    audio.run(50)
    assert.equal(await live.done, 'ended')
})

for (const head of ['apple', 'android']) {
    test(`${head}: WAV and MP3 returned for a PCM request are decoded, then played`, async () => {
        for (const encoded of [
            clip(10, { format: 'wav', contentType: 'audio/wav' }),
            clip(10, { format: 'mp3', contentType: 'audio/mpeg' }),
        ]) {
            const audio = device(head)
            const run = audio.playback.play(ready(encoded))
            await settle()
            assert.equal(audio.state.decodes, 1)
            assert.equal(audio.state.lastDecodeType, encoded.contentType)
            assert.equal(audio.state.opens, 1)
            audio.run(50)
            assert.equal(await run.done, 'ended')
            const written = Buffer.concat(audio.state.written)
            assert.ok(written.subarray(0, clip(20).audio.length).equals(Buffer.from(clip(20).audio)))
            assert.equal(audio.state.requests + audio.state.microphoneOpens, 0)
            assert.equal(audio.state.speakerOpen, false)
        }
    })

    test(`${head}: stop during decode never opens the speaker`, async () => {
        const audio = device(head)
        audio.state.decodeHold = deferred()
        const run = audio.playback.play(ready(clip(10, { format: 'wav', contentType: 'audio/wav' })))
        await settle()
        assert.equal(audio.state.decodes, 1)
        assert.equal(audio.state.opens, 0)
        run.stop()
        assert.equal(await run.done, 'stopped')
        audio.state.decodeHold.resolve()
        await settle()
        assert.equal(audio.state.opens, 0)
        assert.equal(audio.state.speakerOpen, false)
    })
}

test('a decode failure is reported and leaves the speaker closed', async () => {
    const audio = device('android')
    audio.state.failDecode = true
    await assert.rejects(
        audio.playback.play(ready(clip(10, { format: 'mp3', contentType: 'audio/mpeg' }))).done,
        /could not be played/,
    )
    assert.equal(audio.state.opens, 0)
    assert.equal(audio.state.speakerOpen, false)
})

test('a load or open that fails is reported and leaves the speaker closed', async () => {
    const audio = device('apple')
    await assert.rejects(
        audio.playback.play(async () => {
            throw new Error('offline')
        }).done,
        /offline/,
    )
    assert.equal(audio.state.opens, 0)

    audio.state.failOpen = true
    await assert.rejects(audio.playback.play(ready(clip(100))).done, /could not be played/)
    assert.equal(audio.state.speakerOpen, false)
    assert.equal(audio.listenerCount(), 0)
})

test('stop, replacement and session reset during a load ignore the late clip', async () => {
    for (const end of ['stop', 'reset', 'replace']) {
        const audio = device('android')
        const late = deferred()
        let signal
        const run = audio.playback.play((given) => {
            signal = given
            return late.promise
        })
        const next = end === 'replace' ? audio.playback.play(ready(clip(20))) : null
        if (end === 'stop') run.stop()
        if (end === 'reset') audio.session.reset()
        assert.equal(signal.aborted, true)
        assert.equal(await run.done, 'stopped')
        late.resolve(clip(1_000))
        await settle()
        assert.equal(audio.state.opens, next ? 1 : 0)
        if (next) {
            audio.run(50)
            assert.equal(await next.done, 'ended')
        }
    }
})

test('a session reset stops audible playback', async () => {
    const audio = device('apple')
    const run = audio.playback.play(ready(clip(5_000)))
    await settle()
    audio.session.reset()
    assert.equal(audio.state.speakerOpen, false)
    assert.equal(await run.done, 'stopped')
})

test('an Apple open that lands after stop is closed before the next clip opens', async () => {
    const audio = device('apple')
    const hold = deferred()
    audio.state.hold = hold
    const first = audio.playback.play(ready(clip(5_000)))
    await settle()
    assert.equal(audio.state.opens, 1)

    const second = audio.playback.play(ready(clip(20)))
    assert.equal(await first.done, 'stopped')
    await settle()
    assert.equal(audio.state.opens, 1, 'the next open waits for the pending one')

    audio.state.hold = null
    hold.resolve()
    await settle()
    assert.equal(audio.state.opens, 2)
    assert.equal(audio.state.closes, 1)
    assert.equal(audio.state.speakerOpen, true)
    audio.run(50)
    assert.equal(await second.done, 'ended')
    assert.equal(audio.state.speakerOpen, false)
})

test('a call waits for a pending playback open to be closed before it takes the engine', async () => {
    const audio = device('apple')
    const hold = deferred()
    audio.state.hold = hold
    const run = audio.playback.play(ready(clip(5_000)))
    await settle()

    let held = null
    const taking = holdAudioForCall().then((release) => (held = release))
    await settle()
    assert.equal(held, null)

    hold.resolve()
    await taking
    assert.equal(audio.state.speakerOpen, false)
    assert.equal(await run.done, 'stopped')
    held()
})

async function signedIn() {
    const user = {
        userId: 'user-1',
        email: 'ada@example.com',
        displayName: 'Ada',
        spaces: [{ id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
    }
    const session = createSession({
        mode: 'device',
        store: memoryStore(),
        fetch: async (url) => {
            const path = new URL(url).pathname
            const headers = new Headers({ 'content-type': 'application/json' })
            if (path === '/api/antiforgery') headers.append('set-cookie', 'XSRF-TOKEN=synthetic; Path=/')
            const body = path.startsWith('/api/native/')
                ? { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 }
                : user
            return new Response(path === '/api/antiforgery' ? null : JSON.stringify(body), {
                status: path === '/api/antiforgery' ? 204 : 200,
                headers,
            })
        },
    })
    session.bind('https://drover.example')
    await session.signIn(user.email, 'synthetic-password')
    session.useSpace(user.email, 'space-a')
    return session
}

for (const [head, createCall, nativeKey] of [
    ['apple', createAppleCall, 'media'],
    ['android', createAndroidCall, 'voice'],
]) {
    test(`${head}: a real call takes the speaker and never closes later playback`, async () => {
        const audio = device(head)
        const session = await signedIn()
        const probe = deferred()
        const reading = audio.playback.play(ready(clip(5_000)))
        await settle()

        const call = await createCall({
            session,
            threadId: 'thread-1',
            [nativeKey]: audio.native,
            fetch: () => probe.promise,
            connect: async () => assert.fail('a cancelled call opens no socket'),
            clock: { every: () => () => {} },
        })
        assert.equal(await reading.done, 'stopped')
        await assert.rejects(audio.playback.play(ready(clip(100))).done, /A call is using/)

        // Hang up while the server has not answered, then play while the answer is still due.
        const starting = call.start()
        await settle()
        call.close()
        const next = audio.playback.play(ready(clip(2_000)))
        await settle()
        const closes = audio.state.closes
        probe.resolve({ status: 426, headers: new Headers(), text: async () => '' })
        await starting
        call.close()
        assert.equal(audio.state.closes, closes)
        assert.equal(audio.state.speakerOpen, true)
        audio.run(2_100)
        assert.equal(await next.done, 'ended')
    })

    for (const stage of ['speaker', 'microphone']) {
        test(`${head}: a late call ${stage} open is cleaned up before playback`, async () => {
            const audio = device(head)
            const gate = deferred()
            if (stage === 'speaker') audio.state.hold = gate
            else audio.state.capture = gate
            let socket
            const call = await createCall({
                session: await signedIn(),
                threadId: 'thread-1',
                [nativeKey]: audio.native,
                fetch: async () => ({ status: 426, headers: new Headers(), text: async () => '' }),
                connect: async () => ({
                    subscribe(listener) { socket = listener },
                    close() {},
                    send() {},
                }),
                clock: { every: () => () => {} },
            })
            const starting = call.start()
            await settle()
            assert.equal(audio.state.opens, 1)
            if (stage === 'microphone') {
                void socket.message(JSON.stringify({ type: 'ready', model: 'm', voice: 'v' }))
                await settle()
                assert.equal(audio.state.microphoneOpens, 1)
            }
            call.close()
            const next = audio.playback.play(ready(clip(100)))
            await settle()
            assert.equal(audio.state.opens, 1)
            gate.resolve()
            await starting
            await settle()
            assert.equal(audio.state.microphoneOpen, false)
            assert.equal(audio.state.speakerOpen, true)
            audio.run(150)
            assert.equal(await next.done, 'ended')
        })
    }

    test(`${head}: a refused call gives the speaker back once`, async () => {
        const audio = device(head)
        const call = await createCall({
            session: await signedIn(),
            threadId: 'thread-1',
            [nativeKey]: audio.native,
            fetch: async () => ({ status: 403, headers: new Headers(), text: async () => '{}' }),
            connect: async () => assert.fail('a refused call opens no socket'),
            clock: { every: () => () => {} },
        })
        await call.start()

        const reading = audio.playback.play(ready(clip(2_000)))
        await settle()
        const closes = audio.state.closes
        call.close()
        assert.equal(audio.state.closes, closes)
        audio.run(2_100)
        assert.equal(await reading.done, 'ended')
    })
}
