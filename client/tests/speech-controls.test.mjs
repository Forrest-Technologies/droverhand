import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { createDroverClient } from '../src/api.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import { SpeechProblem } from '../src/speech.ts'
import { appendTranscript, createSpeechControls } from '../src/speechControls.ts'

function capture() {
    const clip = Promise.withResolvers()
    const upload = Promise.withResolvers()
    const ready = Promise.withResolvers()
    const writing = Promise.withResolvers()
    const audio = Uint8Array.of(1, 2)
    const words = []
    const requests = []
    const host = {
        platform: 'device',
        recorder(maxBytes) {
            assert.equal(maxBytes, 12)
            return {
                available: () => true,
                async start() {
                    return {
                        done: clip.promise,
                        stop() {
                            clip.resolve({ audio, contentType: 'audio/wav' })
                            return clip.promise
                        },
                    }
                },
                dispose: () => clip.reject(new Error('cancelled')),
            }
        },
    }
    function begin(controls) {
        controls.subscribe(() => {
            if (controls.snapshot().phase === 'recording') ready.resolve()
        })
        return controls.dictate(
            (action, args) => {
                requests.push({ action, args })
                writing.resolve()
                return upload.promise
            },
            { maxRecordingBytes: 12 },
            (text) => words.push(text),
        )
    }
    return { host, begin, ready, writing, clip, audio, upload, words, requests }
}

test('Stop uploads the recording, with the capture bound, and the transcript extends the current draft', async () => {
    const fixture = capture()
    const controls = createSpeechControls(fixture.host)
    assert.equal(controls.snapshot().phase, 'idle')
    const work = fixture.begin(controls)
    await fixture.ready.promise
    assert.equal(fixture.requests.length, 0)
    controls.finish()
    controls.finish()
    await fixture.writing.promise
    const [{ action, args }] = fixture.requests
    assert.equal(action, 'transcribeRecording')
    assert.equal(args.maxBytes, 12)
    assert.equal(args.contentType, 'audio/wav')
    assert.deepEqual(args.audio, Uint8Array.of(1, 2))
    fixture.upload.resolve({ text: 'Sample words' })
    await work
    assert.deepEqual(fixture.words, ['Sample words'])
    assert.deepEqual(fixture.audio, new Uint8Array(2))
    assert.equal(fixture.requests.length, 1)
    assert.equal(appendTranscript('Draft', fixture.words[0]), 'Draft Sample words')
    assert.equal(appendTranscript('Draft\n', fixture.words[0]), 'Draft\nSample words')
    assert.equal(appendTranscript('', '   Sample words '), 'Sample words')
})

for (const stage of ['captured', 'uploading']) {
    test('a session reset discards a clip when ' + stage, async () => {
        const fixture = capture()
        const client = createDroverClient({
            mode: 'device',
            store: memoryStore(),
            speech: () => fixture.host,
        })
        client.bind('https://one.example.test')
        const work = fixture.begin(client.controls)
        await fixture.ready.promise
        client.controls.finish()
        if (stage === 'uploading') await fixture.writing.promise
        client.bind('https://two.example.test')
        fixture.upload.resolve({ text: 'Stale words' })
        await work
        assert.equal(fixture.requests.length, stage === 'uploading' ? 1 : 0)
        if (stage === 'uploading') assert.ok(fixture.requests[0].args.signal.aborted)
        assert.deepEqual(fixture.audio, new Uint8Array(2))
        assert.deepEqual(fixture.words, [])
        assert.equal(client.controls.snapshot().phase, 'idle')
    })
}

test('a call preempts dictation before the probe returns and prevents another clip', async () => {
    const fixture = capture()
    const opening = Promise.withResolvers()
    const client = createDroverClient({
        mode: 'browser',
        pageOrigin: 'https://example.test',
        speech: () => fixture.host,
        call: {
            create: () => ({
                start: () => opening.promise,
                status: () => ({ view: { phase: 'listening' } }),
                end: () => ({ view: null }),
            }),
        },
    })
    const work = fixture.begin(client.controls)
    await fixture.ready.promise
    const call = client.startCall('thread', false)
    await work
    assert.equal(client.controls.snapshot().phase, 'call')
    await fixture.begin(client.controls)
    assert.equal(client.controls.snapshot().phase, 'call')
    assert.deepEqual(fixture.requests, [])
    opening.resolve({ view: { phase: 'listening' } })
    await call
    client.endCall('other')
    assert.equal(client.controls.snapshot().phase, 'call')
    client.endCall('thread')
    assert.equal(client.controls.snapshot().phase, 'idle')
})

test('replacing a playback aborts only the old clip, with no message text sent, and requests PCM on devices', async () => {
    const requests = []
    let abort
    const controls = createSpeechControls({
        platform: 'device',
        playback: {
            play(load) {
                abort = new AbortController()
                return { done: load(abort.signal) }
            },
            stop: () => abort.abort(),
        },
    })
    const request = (action, args) => {
        const work = Promise.withResolvers()
        requests.push({ action, args, work })
        return work.promise
    }
    const messageId = randomUUID()
    const first = controls.play(request, { messageId }, {})
    const choice = { connectionId: randomUUID(), model: 'sample', voice: 'warm' }
    const second = controls.play(request, { sample: 'live', choice }, {})
    assert.equal(requests[0].action, 'speakText')
    assert.deepEqual(requests[0].args, {
        messageId,
        format: 'pcm',
        maxCharacters: undefined,
        signal: requests[0].args.signal,
    })
    assert.equal(requests[0].args.signal.aborted, true)
    assert.equal(requests[1].action, 'sampleLiveVoice')
    assert.equal(requests[1].args.choice, choice)
    requests[0].work.reject(new Error('old'))
    await first
    assert.deepEqual(controls.snapshot(), { phase: 'playing', id: 'live' })
    assert.equal(requests[1].args.signal.aborted, false)
    requests[1].work.reject(new SpeechProblem('This device cannot play this kind of audio.'))
    await second
    assert.match(controls.snapshot().error, /PCM/)
})

test('voice previews distinguish provider credit, throttling and service failures from playback', async () => {
    for (const [status, hint] of [[402, /billing/i], [429, /try again/i], [502, /speech service/i]]) {
        const controls = createSpeechControls({
            platform: 'device',
            playback: {
                play: (load) => ({ done: load(new AbortController().signal) }),
                stop() {},
            },
        })
        const privateText = randomUUID()
        const choice = { connectionId: randomUUID(), model: 'sample', voice: 'warm' }
        await controls.play(async (action, args) => {
            assert.equal(action, 'speakText')
            assert.equal(args.format, 'pcm')
            assert.equal(args.model, choice.model)
            throw new ApiError(status, privateText)
        }, { sample: 'speak', choice }, {})
        const state = controls.snapshot()
        assert.equal(state.phase, 'idle')
        assert.match(state.error, hint)
        assert.ok(!state.error.includes(privateText))
        assert.doesNotMatch(state.error, /play this audio/)
        await controls.play(async () => ({}), { sample: 'speak', choice }, {})
        assert.equal(controls.snapshot().error, undefined)
    }
})

test('recording limits and provider errors leave the draft alone and never echo private text', async () => {
    for (const [status, hint] of [[413, /12 bytes/], [502, /transcribe/], [402, /billing/i], [429, /try again/i]]) {
        const fixture = capture()
        const controls = createSpeechControls(fixture.host)
        const work = fixture.begin(controls)
        await fixture.ready.promise
        controls.finish()
        await fixture.writing.promise
        const privateText = randomUUID()
        fixture.upload.reject(new ApiError(status, privateText))
        await work
        assert.ok(!controls.snapshot().error.includes(privateText))
        assert.match(controls.snapshot().error, hint)
        assert.deepEqual(fixture.words, [])
    }
})

test('a failed call releases the speech controls', async () => {
    const client = createDroverClient({
        mode: 'browser',
        pageOrigin: 'https://example.test',
        speech: () => capture().host,
        call: {
            create: () => ({
                async start() {
                    throw new Error('unavailable')
                },
                status: () => ({ view: null }),
            }),
        },
    })
    await assert.rejects(client.startCall('thread', false), /unavailable/)
    assert.equal(client.controls.snapshot().phase, 'idle')
})

test('unsupported capture never opens a microphone or uploads anything', async () => {
    const controls = createSpeechControls({
        recorder: () => ({ available: () => false, start: assert.fail, dispose() {} }),
    })
    await controls.dictate(assert.fail, {}, assert.fail)
    assert.match(controls.snapshot().error, /unavailable/)
})
