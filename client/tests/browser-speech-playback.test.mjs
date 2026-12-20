import assert from 'node:assert/strict'
import test from 'node:test'
import { createBrowserSpeechPlayback, SpeechPlaybackProblem } from '../src/browserSpeechPlayback.ts'

const pcm = () => ({ format: 'pcm', contentType: 'audio/pcm', audio: new Uint8Array([0, 0, 0, 64, 0, 192]) })
const mp3 = () => ({ format: 'mp3', contentType: 'audio/mpeg', audio: new Uint8Array([1, 2, 3, 4]) })
const settle = () => new Promise((resolve) => setImmediate(resolve))

function harness({ state = 'running', resumes = true, decode = 'promise' } = {}) {
    const contexts = []
    const resets = new Set()
    const pageHides = new Set()
    const session = {
        onReset(listener) {
            resets.add(listener)
            return () => resets.delete(listener)
        },
    }
    const host = {
        pageEvents: {
            addEventListener: (_type, listener) => pageHides.add(listener),
            removeEventListener: (_type, listener) => pageHides.delete(listener),
        },
        createAudioContext() {
            const context = {
                state,
                destination: {},
                resumed: 0,
                closed: 0,
                buffers: [],
                sources: [],
                decoded: [],
                resume() {
                    this.resumed += 1
                    if (resumes) this.state = 'running'
                    return Promise.resolve()
                },
                close() {
                    this.closed += 1
                    return Promise.resolve()
                },
                createBuffer(channels, length, rate) {
                    const data = new Float32Array(length)
                    const buffer = { channels, length, rate, getChannelData: () => data }
                    this.buffers.push(buffer)
                    return buffer
                },
                createBufferSource() {
                    const source = {
                        buffer: null,
                        onended: null,
                        started: 0,
                        stopped: 0,
                        connect() {},
                        disconnect() {},
                        start() {
                            this.started += 1
                        },
                        stop() {
                            this.stopped += 1
                        },
                    }
                    this.sources.push(source)
                    return source
                },
                decodeAudioData(data, resolve, reject) {
                    this.decoded.push(data)
                    const buffer = { decoded: true }
                    if (decode === 'callback') return void queueMicrotask(() => resolve(buffer))
                    if (decode === 'hang') return new Promise(() => {})
                    if (decode === 'fail') {
                        const error = new Error('secret decoder detail')
                        queueMicrotask(() => reject(error))
                        return Promise.reject(error)
                    }
                    return Promise.resolve(buffer)
                },
            }
            contexts.push(context)
            return context
        },
    }
    return {
        contexts,
        resets,
        pageHides,
        playback: createBrowserSpeechPlayback(session, host),
        another: () => createBrowserSpeechPlayback(session, host),
        source: (index = 0) => contexts[index].sources[0],
        /** Nothing is left listening, open, or audible. */
        assertReleased() {
            assert.equal(resets.size, 0)
            assert.equal(pageHides.size, 0)
            for (const context of contexts) {
                assert.equal(context.closed, 1)
                for (const source of context.sources) assert.equal(source.stopped, 1)
            }
        },
    }
}

test('nothing opens until play, which unlocks audio before it returns', async () => {
    const h = harness({ state: 'suspended' })
    assert.equal(h.contexts.length, 0)
    assert.equal(h.resets.size + h.pageHides.size, 0)
    let asked = false
    const run = h.playback.play(async () => {
        asked = true
        return pcm()
    })
    assert.equal(h.contexts[0].resumed, 1)
    assert.ok(asked)
    run.stop()
    assert.equal(await run.done, 'stopped')
    h.assertReleased()
})

test('PCM plays as 24 kHz mono and releases when it ends', async () => {
    for (const clip of [pcm(), { contentType: 'audio/pcm', sampleRateHz: 24000, audio: pcm().audio }]) {
        const h = harness()
        const run = h.playback.play(async () => clip)
        await settle()
        const [buffer] = h.contexts[0].buffers
        assert.deepEqual([buffer.channels, buffer.length, buffer.rate], [1, 3, 24000])
        assert.deepEqual([...buffer.getChannelData(0)], [0, 0.5, -0.5])
        assert.equal(h.contexts[0].decoded.length, 0)
        assert.equal(h.source().started, 1)
        h.source().onended()
        assert.equal(await run.done, 'ended')
        h.assertReleased()
    }
})

test('encoded audio is decoded from a copy, by promise or by callback', async () => {
    for (const decode of ['promise', 'callback']) {
        const h = harness({ decode })
        const clip = mp3()
        const run = h.playback.play(async () => clip)
        await settle()
        assert.deepEqual([...new Uint8Array(h.contexts[0].decoded[0])], [1, 2, 3, 4])
        assert.notEqual(h.contexts[0].decoded[0], clip.audio.buffer)
        assert.deepEqual(h.source().buffer, { decoded: true })
        h.source().onended()
        assert.equal(await run.done, 'ended')
    }
})

for (const [name, end] of [
    ['stop on the run', (h, run) => run.stop()],
    ['stop on the playback', (h) => h.playback.stop()],
    ['pagehide', (h) => [...h.pageHides].forEach((listener) => listener())],
    ['session reset', (h) => [...h.resets].forEach((listener) => listener())],
]) {
    test(`${name} silences audible audio at once`, async () => {
        const h = harness()
        const run = h.playback.play(async () => pcm())
        await settle()
        end(h, run)
        h.assertReleased()
        assert.equal(await run.done, 'stopped')
    })

    test(`${name} cancels a load, and a late clip never plays`, async () => {
        const h = harness()
        let signal
        let deliver
        const run = h.playback.play(
            (given) =>
                new Promise((resolve) => {
                    signal = given
                    deliver = resolve
                }),
        )
        end(h, run)
        assert.ok(signal.aborted)
        assert.equal(await run.done, 'stopped')
        deliver(pcm())
        await settle()
        assert.equal(h.contexts[0].sources.length, 0)
        h.assertReleased()
    })
}

test('stop does not wait for a decode that never settles', async () => {
    const h = harness({ decode: 'hang' })
    const run = h.playback.play(async () => mp3())
    await settle()
    run.stop()
    assert.equal(await run.done, 'stopped')
    h.assertReleased()
})

test('stop as the clip arrives starts nothing', async () => {
    const h = harness()
    let run
    run = h.playback.play(async () => {
        queueMicrotask(() => run.stop())
        return pcm()
    })
    assert.equal(await run.done, 'stopped')
    assert.equal(h.contexts[0].sources.length, 0)
})

test('a newer play replaces the older one across instances, and an old handle stays harmless', async () => {
    const h = harness()
    const first = h.playback.play(async () => pcm())
    await settle()
    const other = h.another()
    const second = other.play(async () => pcm())
    assert.equal(h.source(0).stopped, 1)
    assert.equal(await first.done, 'stopped')
    await settle()
    first.stop()
    h.playback.stop()
    assert.equal(h.source(1).stopped, 0)
    h.source(1).onended()
    assert.equal(await second.done, 'ended')
    assert.equal(h.resets.size + h.pageHides.size, 0)
})

test('load errors pass through and playback errors say nothing about the audio', async () => {
    const refused = new Error('You cannot read replies aloud in this space.')
    const cases = [
        [harness(), async () => Promise.reject(refused), (error) => error === refused],
        [harness(), () => {
            throw refused
        }, (error) => error === refused],
        [harness({ decode: 'fail' }), async () => mp3(), /could not be played/],
        [harness(), async () => ({ ...pcm(), audio: new Uint8Array(3) }), /could not be played/],
        [harness(), async () => ({ ...pcm(), audio: new Uint8Array(0) }), /could not be played/],
        [harness({ state: 'suspended', resumes: false }), async () => pcm(), /blocked audio/],
    ]
    for (const [h, load, expected] of cases) {
        await assert.rejects(h.playback.play(load).done, expected)
        assert.equal(h.contexts[0].sources.length, 0)
        h.assertReleased()
    }
})

test('a page without Web Audio refuses without loading', async () => {
    let asked = false
    const playback = createBrowserSpeechPlayback({ onReset: () => () => {} })
    const run = playback.play(async () => {
        asked = true
        return pcm()
    })
    await assert.rejects(run.done, SpeechPlaybackProblem)
    assert.equal(asked, false)
})

test('a later play or stop never aborts a loader after playback ended', async () => {
    const h = harness()
    let signal
    const first = h.playback.play(async (request) => {
        signal = request
        return pcm()
    })
    await settle()
    h.source().onended()
    assert.equal(await first.done, 'ended')
    const next = h.another().play(async () => pcm())
    first.stop()
    h.playback.stop()
    assert.equal(signal.aborted, false)
    next.stop()
    assert.equal(await next.done, 'stopped')
    h.assertReleased()
})
