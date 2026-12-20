import test from 'node:test'
import assert from 'node:assert/strict'
import {
    createBrowserRecorder,
    recordingDefaultMaxDurationMs,
    recordingMaxDurationMs,
} from '../src/browserRecorder.ts'
import { createSession } from '../src/session.ts'
import { transcribeRecordingOf } from '../src/speech.ts'

const tick = () => new Promise((resolve) => setImmediate(resolve))

function fakeChunk(bytes, read) {
    const data = Uint8Array.from(bytes)
    return { size: data.byteLength, arrayBuffer: read ?? (async () => data.slice().buffer) }
}

function fakeStream() {
    const track = { stopped: 0, stop() { this.stopped += 1 } }
    return { track, getTracks: () => [track] }
}

function setup(options = {}, liveSession) {
    const {
        supported = ['audio/webm;codecs=opus', 'audio/webm'],
        mimeType,
        getUserMedia,
        startThrows = false,
        ...limits
    } = options
    const asked = []
    const streams = []
    const recorders = []
    const listeners = new Set()
    const resets = new Set()

    class FakeRecorder {
        static isTypeSupported(type) {
            return supported.includes(type)
        }
        state = 'inactive'
        ondataavailable = null
        onerror = null
        onstop = null
        /** Delivered by stop(), ahead of the stop event. */
        last = fakeChunk([9])
        stops = 0
        constructor(stream, init) {
            this.stream = stream
            this.asked = init.mimeType
            this.mimeType = mimeType ?? init.mimeType
            recorders.push(this)
        }
        start(timeslice) {
            if (startThrows) throw new Error('vendor detail')
            this.timeslice = timeslice
            this.state = 'recording'
        }
        stop() {
            this.stops += 1
            this.state = 'inactive'
            const { ondataavailable, onstop } = this
            queueMicrotask(() => {
                ondataavailable?.({ data: this.last })
                onstop?.()
            })
        }
        emit(chunk) {
            this.ondataavailable?.({ data: chunk })
        }
    }

    const session = {
        onReset(listener) {
            resets.add(listener)
            return () => resets.delete(listener)
        },
    }
    const recorder = createBrowserRecorder(liveSession ?? session, {
        mediaRecorder: FakeRecorder,
        getUserMedia: (constraints) => {
            asked.push(constraints)
            if (getUserMedia) return getUserMedia(constraints)
            const stream = fakeStream()
            streams.push(stream)
            return Promise.resolve(stream)
        },
        pageEvents: {
            addEventListener: (_type, listener) => listeners.add(listener),
            removeEventListener: (_type, listener) => listeners.delete(listener),
        },
        ...limits,
    })
    const hidePage = () => [...listeners].forEach((listener) => listener())
    // Iterates the live set, as the session does.
    const reset = () => resets.forEach((listener) => listener())
    return { recorder, asked, streams, recorders, listeners, resets, hidePage, reset }
}

function deferred() {
    let resolve
    let reject
    const promise = new Promise((yes, no) => {
        resolve = yes
        reject = no
    })
    return { promise, resolve, reject }
}

const released = (stream) => stream.track.stopped > 0

test('nothing opens until start, and stop returns the audio ready to transcribe', async () => {
    const { recorder, asked, streams, recorders, listeners, resets } = setup()
    assert.equal(recorder.available(), true)
    assert.equal(asked.length, 0)
    assert.equal(listeners.size, 0)
    assert.equal(resets.size, 0)

    const session = await recorder.start()
    assert.equal(asked.length, 1)
    assert.equal(recorders[0].asked, 'audio/webm;codecs=opus')
    assert.ok(recorders[0].timeslice > 0)
    recorders[0].emit(fakeChunk([1, 2]))
    recorders[0].emit(fakeChunk([]))
    recorders[0].emit(fakeChunk([3]))

    const stopping = session.stop()
    assert.equal(session.stop(), stopping)
    const recording = await stopping
    assert.deepEqual(recording, { audio: Uint8Array.from([1, 2, 3, 9]), contentType: 'audio/webm', limitReached: false })
    assert.equal(await session.done, recording)
    assert.equal(recorders[0].stops, 1)
    assert.ok(released(streams[0]))
    assert.equal(listeners.size, 0)
    assert.equal(resets.size, 0)
    assert.equal(transcribeRecordingOf({ ...recording }).contentType, 'audio/webm')

    await recorder.start()
    assert.equal(streams.length, 2)
    recorder.cancel()
})

test('the first supported type is used and reported as its base type', async () => {
    for (const [supported, mimeType, expected] of [
        [['audio/mp4'], 'audio/mp4;codecs=mp4a.40.2', 'audio/mp4'],
        [['audio/ogg;codecs=opus'], '', 'audio/ogg'],
        [['audio/webm'], undefined, 'audio/webm'],
    ]) {
        const { recorder } = setup({ supported, mimeType })
        const session = await recorder.start()
        assert.equal((await session.stop()).contentType, expected)
    }
})

test('a browser that cannot record says so without asking for the microphone', async () => {
    const { recorder, asked } = setup({ supported: ['audio/aac'] })
    assert.equal(recorder.available(), false)
    await assert.rejects(recorder.start(), /cannot record audio/)
    assert.equal(asked.length, 0)

    const bare = createBrowserRecorder({ onReset: () => () => {} })
    assert.equal(bare.available(), false)
    await assert.rejects(bare.start(), /cannot record audio/)
})

test('a type the server does not take, or a recorder that will not start, releases the microphone', async () => {
    for (const options of [{ mimeType: 'video/x-matroska' }, { startThrows: true }]) {
        const { recorder, streams, listeners, resets } = setup(options)
        await assert.rejects(recorder.start(), { message: 'This browser could not start recording.' })
        assert.ok(released(streams[0]))
        assert.equal(listeners.size, 0)
        assert.equal(resets.size, 0)
    }
})

test('microphone refusals are clear and leave the recorder ready to try again', async () => {
    for (const [name, message] of [
        ['NotAllowedError', 'Allow the microphone to record.'],
        ['NotFoundError', 'No microphone was found.'],
        ['AbortError', 'The microphone could not be opened.'],
    ]) {
        const error = Object.assign(new Error('vendor detail'), { name })
        const { recorder, asked, listeners, resets } = setup({ getUserMedia: () => Promise.reject(error) })
        await assert.rejects(recorder.start(), { message })
        await assert.rejects(recorder.start(), { message })
        assert.equal(asked.length, 2)
        assert.equal(listeners.size, 0)
        assert.equal(resets.size, 0)
    }
    const thrown = setup({ getUserMedia: () => { throw new Error('vendor detail') } })
    await assert.rejects(thrown.recorder.start(), { message: 'The microphone could not be opened.' })
})

test('a second start is refused without disturbing the first', async () => {
    const reading = deferred()
    const { recorder, asked, recorders } = setup()
    const first = recorder.start()
    await assert.rejects(recorder.start(), /already in progress/)
    const session = await first
    await assert.rejects(recorder.start(), /already in progress/)
    recorders[0].last = fakeChunk([7], () => reading.promise)
    const stopping = session.stop()
    await tick()
    await assert.rejects(recorder.start(), /already in progress/)
    reading.resolve(Uint8Array.from([7]).buffer)
    assert.deepEqual((await stopping).audio, Uint8Array.from([7]))
    assert.equal(asked.length, 1)
})

test('cancel, reset, dispose and pagehide while permission is pending release the late microphone', async () => {
    for (const end of [
        (harness) => harness.recorder.cancel(),
        (harness) => harness.reset(),
        (harness) => harness.recorder.dispose(),
        (harness) => harness.hidePage(),
    ]) {
        const pending = deferred()
        const harness = setup({ getUserMedia: () => pending.promise })
        const starting = harness.recorder.start()
        end(harness)
        await assert.rejects(starting, { name: 'AbortError' })
        const stream = fakeStream()
        pending.resolve(stream)
        await tick()
        assert.ok(released(stream))
        assert.equal(harness.recorders.length, 0)
        assert.equal(harness.listeners.size, 0)
        assert.equal(harness.resets.size, 0)
    }
})

test('a cancelled attempt that answers late does not disturb the next one', async () => {
    const answers = [deferred(), deferred()]
    let call = 0
    const { recorder, recorders } = setup({ getUserMedia: () => answers[call++].promise })
    const first = recorder.start()
    recorder.cancel()
    const second = recorder.start()
    await assert.rejects(first, { name: 'AbortError' })
    const stream = fakeStream()
    answers[1].resolve(stream)
    const session = await second
    answers[0].reject(new Error('late refusal'))
    await tick()
    assert.equal(stream.track.stopped, 0)
    assert.equal(recorders.length, 1)
    assert.deepEqual((await session.stop()).audio, Uint8Array.from([9]))
})

test('cancel, reset, dispose and pagehide discard a running recording', async () => {
    for (const end of [
        (harness) => harness.recorder.cancel(),
        (harness) => harness.reset(),
        (harness) => harness.recorder.dispose(),
        (harness) => harness.hidePage(),
    ]) {
        const harness = setup()
        const session = await harness.recorder.start()
        harness.recorders[0].emit(fakeChunk([1]))
        end(harness)
        await assert.rejects(session.done, { name: 'AbortError' })
        await assert.rejects(session.stop(), { name: 'AbortError' })
        assert.ok(released(harness.streams[0]))
        assert.equal(harness.recorders[0].state, 'inactive')
        assert.equal(harness.listeners.size, 0)
        assert.equal(harness.resets.size, 0)
    }
})

test('cancel while the audio is being read still discards it', async () => {
    const reading = deferred()
    const { recorder, recorders, streams } = setup()
    const session = await recorder.start()
    recorders[0].last = fakeChunk([1], () => reading.promise)
    const stopping = session.stop()
    await tick()
    assert.ok(released(streams[0]), 'the microphone is released before the audio is read')
    recorder.cancel()
    await assert.rejects(stopping, { name: 'AbortError' })
    reading.resolve(Uint8Array.from([1]).buffer)
    await tick()
    const next = await recorder.start()
    assert.deepEqual((await next.stop()).audio, Uint8Array.from([9]))
})

test('a reset while the audio is being read discards it, however the read settles', async () => {
    for (const settle of [
        (reading) => reading.resolve(Uint8Array.from([1]).buffer),
        (reading) => reading.reject(new Error('vendor detail')),
    ]) {
        const reading = deferred()
        const { recorder, recorders, listeners, resets, reset } = setup()
        const session = await recorder.start()
        recorders[0].last = fakeChunk([1], () => reading.promise)
        const stopping = session.stop()
        await tick()
        reset()
        assert.equal(listeners.size, 0)
        assert.equal(resets.size, 0)
        settle(reading)
        await assert.rejects(stopping, { name: 'AbortError' })
        await assert.rejects(session.done, { name: 'AbortError' })
    }
})

test('the browser session keeps capture in the same space and discards it on switch or sign-out', async () => {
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
    const { recorder, streams, recorders } = setup({}, session)
    const first = await recorder.start()
    session.useSpace(account, 'first')
    assert.equal(recorders[0].state, 'recording')
    session.useSpace(account, 'second')
    await assert.rejects(first.done, { name: 'AbortError' })
    assert.ok(released(streams[0]))

    const second = await recorder.start()
    const discarded = assert.rejects(second.done, { name: 'AbortError' })
    await session.signOut()
    await discarded
    assert.ok(released(streams[1]))
})

test('each reset ends only the attempt then under way, and the recorder records again', async () => {
    const pending = deferred()
    let call = 0
    const late = fakeStream()
    const fresh = []
    const { recorder, resets, reset } = setup({
        getUserMedia: () => {
            if (call++ === 0) return pending.promise
            fresh.push(fakeStream())
            return Promise.resolve(fresh.at(-1))
        },
    })
    reset()

    const first = recorder.start()
    reset()
    await assert.rejects(first, { name: 'AbortError' })
    const second = await recorder.start()
    pending.resolve(late)
    await tick()
    assert.ok(released(late))
    assert.equal(fresh[0].track.stopped, 0, 'the late microphone does not disturb the next recording')

    reset()
    await assert.rejects(second.done, { name: 'AbortError' })
    const third = await recorder.start()
    assert.equal(resets.size, 1)
    assert.deepEqual((await third.stop()).audio, Uint8Array.from([9]))
    assert.equal(resets.size, 0)
})

test('a disposed recorder never opens the microphone again', async () => {
    const { recorder, asked, listeners, resets } = setup()
    recorder.dispose()
    recorder.dispose()
    assert.equal(recorder.available(), false)
    await assert.rejects(recorder.start(), /closed/)
    assert.equal(asked.length, 0)
    assert.equal(listeners.size, 0)
    assert.equal(resets.size, 0)
})

test('audio past the size bound is discarded, during recording or in the last piece', async () => {
    const during = setup({ maxBytes: 3 })
    const first = await during.recorder.start()
    during.recorders[0].emit(fakeChunk([1, 2, 3]))
    during.recorders[0].emit(fakeChunk([4]))
    await assert.rejects(first.done, { status: 413, message: 'A recording may be at most 3 bytes.' })
    assert.ok(released(during.streams[0]))
    assert.equal(during.recorders[0].state, 'inactive')

    const atEnd = setup({ maxBytes: 3 })
    const second = await atEnd.recorder.start()
    atEnd.recorders[0].emit(fakeChunk([1, 2, 3]))
    await assert.rejects(second.stop(), { status: 413 })

    const exact = setup({ maxBytes: 3 })
    const third = await exact.recorder.start()
    exact.recorders[0].emit(fakeChunk([1, 2]))
    assert.equal((await third.stop()).audio.byteLength, 3)
})

test('the time bound stops the recording and keeps the audio', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    for (const [asked, bound] of [
        [undefined, recordingDefaultMaxDurationMs],
        [2000, 2000],
        [Number.MAX_SAFE_INTEGER, recordingMaxDurationMs],
    ]) {
        const { recorder, recorders, streams } = setup({ maxDurationMs: asked })
        const session = await recorder.start()
        t.mock.timers.tick(bound - 1)
        assert.equal(recorders[0].stops, 0)
        t.mock.timers.tick(1)
        const recording = await session.done
        assert.equal(recording.limitReached, true)
        assert.deepEqual(recording.audio, Uint8Array.from([9]))
        assert.ok(released(streams[0]))
    }
})

test('limits that are not positive whole numbers are refused', () => {
    for (const value of [0, -1, 1.5, Number.NaN]) {
        assert.throws(() => setup({ maxBytes: value }), /limit could not be read/)
        assert.throws(() => setup({ maxDurationMs: value }), /limit could not be read/)
    }
})

test('failures while recording are reported and release the microphone', async () => {
    for (const [break_, message] of [
        [(media) => media.onerror(), 'The recording failed. Try again.'],
        [(media) => media.onstop(), 'The microphone stopped. Record again.'],
    ]) {
        const { recorder, recorders, streams } = setup()
        const session = await recorder.start()
        break_(recorders[0])
        await assert.rejects(session.done, { message })
        assert.ok(released(streams[0]))
    }

    const unreadable = setup()
    const first = await unreadable.recorder.start()
    unreadable.recorders[0].last = fakeChunk([1], () => Promise.reject(new Error('vendor detail')))
    await assert.rejects(first.stop(), { message: 'The recording could not be read. Try again.' })

    const empty = setup()
    const second = await empty.recorder.start()
    empty.recorders[0].last = fakeChunk([])
    await assert.rejects(second.stop(), { message: 'Nothing was recorded. Try again.' })
})
