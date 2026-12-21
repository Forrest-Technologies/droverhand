import assert from 'node:assert/strict'
import test from 'node:test'
import {
    browserAudioAvailable,
    classifyMediaError,
    createBrowserCallPorts,
    createBrowserMicrophone,
    createBrowserSpeaker,
    createPcmResampler,
    limits,
    pcm16ToFloat32,
} from '../src/call/index.ts'

function int16Bytes(values) {
    const out = new Uint8Array(values.length * 2)
    const view = new DataView(out.buffer)
    for (let i = 0; i < values.length; i += 1) {
        view.setInt16(i * 2, values[i], true)
    }
    return out
}

function readInt16(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    const values = []
    for (let i = 0; i + 1 < bytes.byteLength; i += 2) {
        values.push(view.getInt16(i, true))
    }
    return values
}

function createFakeAudioContext({ sampleRate = limits.sampleRate, state = 'running', hangResume = false } = {}) {
    const sources = []
    const processors = []
    const gains = []
    const streamSources = []
    const context = {
        sampleRate,
        currentTime: 0,
        state,
        destination: { kind: 'destination' },
        resumes: 0,
        closes: 0,
        sources,
        processors,
        gains,
        streamSources,
        resume() {
            this.resumes += 1
            if (hangResume) return new Promise(() => {})
            this.state = 'running'
            return Promise.resolve()
        },
        close() {
            this.closes += 1
            this.state = 'closed'
            return Promise.resolve()
        },
        createBuffer(channels, length, rate) {
            const data = new Float32Array(length)
            return {
                channels,
                length,
                sampleRate: rate,
                data,
                getChannelData(index) {
                    assert.equal(index, 0)
                    return data
                },
            }
        },
        createBufferSource() {
            const source = {
                buffer: null,
                onended: null,
                startedAt: null,
                stopped: 0,
                disconnected: 0,
                connectedTo: [],
                connect(dest) {
                    this.connectedTo.push(dest)
                },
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
            sources.push(source)
            return source
        },
        createMediaStreamSource(stream) {
            const node = {
                stream,
                connectedTo: [],
                disconnected: 0,
                connect(dest) {
                    this.connectedTo.push(dest)
                },
                disconnect() {
                    this.disconnected += 1
                },
            }
            streamSources.push(node)
            return node
        },
        createScriptProcessor(bufferSize, inputChannels, outputChannels) {
            const node = {
                bufferSize,
                inputChannels,
                outputChannels,
                onaudioprocess: null,
                connectedTo: [],
                disconnected: 0,
                connect(dest) {
                    this.connectedTo.push(dest)
                },
                disconnect() {
                    this.disconnected += 1
                },
                emit(samples) {
                    const input = samples instanceof Float32Array ? samples : Float32Array.from(samples)
                    const output = new Float32Array(input.length).fill(1)
                    this.onaudioprocess?.({
                        inputBuffer: { getChannelData: () => input },
                        outputBuffer: { getChannelData: () => output },
                    })
                    return output
                },
            }
            processors.push(node)
            return node
        },
        createGain() {
            const node = {
                gain: { value: 1 },
                connectedTo: [],
                disconnected: 0,
                connect(dest) {
                    this.connectedTo.push(dest)
                },
                disconnect() {
                    this.disconnected += 1
                },
            }
            gains.push(node)
            return node
        },
    }
    return context
}

function createFakeStream() {
    const track = {
        stopped: 0,
        stop() {
            this.stopped += 1
        },
        getSettings() {
            return { echoCancellation: true }
        },
    }
    return {
        track,
        getTracks() {
            return [track]
        },
    }
}

test('pcm16ToFloat32 decodes signed little-endian samples and preserves a split odd byte', () => {
    const raw = int16Bytes([-32768, 0, 16384, 32767])
    const first = pcm16ToFloat32(raw.subarray(0, 3))
    assert.equal(first.samples.length, 1)
    assert.equal(first.samples[0], -1)
    assert.equal(first.remainder, raw[2])

    const second = pcm16ToFloat32(raw.subarray(3), first.remainder)
    assert.equal(second.remainder, null)
    assert.equal(second.samples.length, 3)
    assert.equal(second.samples[0], 0)
    assert.equal(second.samples[1], 0.5)
    assert.ok(second.samples[2] > 0.999 && second.samples[2] <= 1)
})

test('createPcmResampler handles 24 kHz passthrough, 48 kHz 2:1, and stateful 44.1 kHz ratios', () => {
    const direct = createPcmResampler(24000, 24000)
    const directPcm = direct.push(Float32Array.from([-1.5, -1, 0, 0.5, 1, 2, Number.NaN]))
    assert.deepEqual(readInt16(directPcm), [-32768, -32768, 0, 16384, 32767, 32767, 0])

    const half = createPcmResampler(48000, 24000)
    const halfPcm = half.push(Float32Array.from([0.5, 0.25, -0.5, -0.25]))
    assert.deepEqual(readInt16(halfPcm), [16384, -16384])

    const ratio = createPcmResampler(44100, 24000)
    const blockA = new Float32Array(200).fill(0.25)
    const blockB = new Float32Array(241).fill(0.25)
    const outA = readInt16(ratio.push(blockA))
    const outB = readInt16(ratio.push(blockB))
    assert.equal(outA.length + outB.length, 240)
    assert.ok(outA.every((value) => value === 8192))
    assert.ok(outB.every((value) => value === 8192))
})

test('classifyMediaError maps browser DOMException names to contract capture states', () => {
    assert.equal(classifyMediaError({ name: 'NotAllowedError' }), 'permission')
    assert.equal(classifyMediaError({ name: 'PermissionDeniedError' }), 'permission')
    assert.equal(classifyMediaError({ name: 'SecurityError' }), 'permission')
    assert.equal(classifyMediaError({ name: 'NotFoundError' }), 'missing')
    assert.equal(classifyMediaError({ name: 'DevicesNotFoundError' }), 'missing')
    assert.equal(classifyMediaError({ name: 'NotReadableError' }), 'failed')
    assert.equal(classifyMediaError(new Error('unexpected')), 'failed')
})

test('createBrowserCallPorts never prompts or allocates audio up front and withholds a face until authorized', () => {
    let mediaCalls = 0
    let contextCalls = 0
    const ports = createBrowserCallPorts({
        getUserMedia: async () => {
            mediaCalls += 1
            return createFakeStream()
        },
        createAudioContext: () => {
            contextCalls += 1
            return createFakeAudioContext()
        },
        reducedMotion: false,
        narrow: true,
    })
    assert.equal(mediaCalls, 0)
    assert.equal(contextCalls, 0)
    assert.equal(ports.microphone.availability, 'ok')
    assert.equal(ports.speaker.cancelsEcho, true)
    assert.equal(ports.avatar.offersVideo, false)
    assert.equal(ports.avatar.policyAllowsAvatar, false)
    assert.equal(ports.avatar.face, 'still')
    ports.avatar.showLive(Uint8Array.from([0xff, 0xd8, 0xff]), { answer: 1, audioMs: 40 })
    assert.equal(ports.avatar.face, 'still')
    ports.avatar.showStalled()
    assert.equal(ports.avatar.face, 'stalled')
    ports.close()
    ports.close()
})

test('browser speaker schedules PCM16 buffers without blocking on suspended resume and tracks interruption playedMs', () => {
    const context = createFakeAudioContext({ state: 'suspended', hangResume: true })
    const speaker = createBrowserSpeaker({
        createAudioContext: () => context,
    })
    speaker.open()
    assert.equal(context.resumes, 1)

    // Two consecutive 250 ms chunks (6,000 samples = 12,000 bytes each at 24 kHz).
    const chunk = new Uint8Array(12_000)
    speaker.enqueue(chunk)
    speaker.enqueue(chunk)
    assert.equal(context.sources.length, 2)
    assert.equal(context.sources[0].startedAt, 0)
    assert.equal(context.sources[1].startedAt, 0.25)
    assert.equal(context.sources[0].buffer.sampleRate, 24000)

    // Advance 350 ms into the 500 ms answer and interrupt.
    context.currentTime = 0.35
    assert.equal(speaker.playedMs(), 350)
    speaker.flush()
    assert.equal(context.sources[0].stopped, 1)
    assert.equal(context.sources[1].stopped, 1)
    assert.equal(context.sources[0].disconnected, 1)
    assert.equal(context.sources[1].disconnected, 1)
    // Played time remains monotonic after flush and does not regress or double-count.
    assert.equal(speaker.playedMs(), 350)

    // Next answer starts cleanly at currentTime (0.50 s) with no stale cursor.
    context.currentTime = 0.5
    speaker.enqueue(chunk)
    assert.equal(context.sources[2].startedAt, 0.5)
    context.currentTime = 0.65
    assert.equal(speaker.playedMs(), 500)

    // Natural end of third chunk settles cleanly once.
    context.currentTime = 0.8
    context.sources[2].onended?.()
    assert.equal(speaker.playedMs(), 600)

    speaker.close()
    speaker.close()
    assert.equal(context.closes, 1)
    speaker.enqueue(chunk)
    assert.equal(context.sources.length, 3)
})

test('browser microphone captures resampled 24 kHz PCM16 through a muted sink and stops tracks on close', async () => {
    const contexts = []
    const stream = createFakeStream()
    const constraintsSeen = []
    const mic = createBrowserMicrophone({
        getUserMedia: async (constraints) => {
            constraintsSeen.push(constraints)
            return stream
        },
        createAudioContext: () => {
            const ctx = createFakeAudioContext({ sampleRate: 48000 })
            contexts.push(ctx)
            return ctx
        },
    })
    const captured = []
    const result = await mic.open((pcm) => captured.push(pcm))
    assert.equal(result, undefined)
    assert.deepEqual(constraintsSeen[0], {
        audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
        },
    })
    assert.equal(contexts.length, 1)
    assert.equal(contexts[0].gains.length, 1)
    assert.equal(contexts[0].gains[0].gain.value, 0)
    assert.equal(contexts[0].streamSources[0].connectedTo[0], contexts[0].processors[0])
    assert.equal(contexts[0].processors[0].connectedTo[0], contexts[0].gains[0])
    assert.equal(contexts[0].gains[0].connectedTo[0], contexts[0].destination)

    const output = contexts[0].processors[0].emit([0.5, 0.5, -0.5, -0.5])
    assert.ok(output.every((sample) => sample === 0))
    assert.equal(captured.length, 1)
    assert.deepEqual(readInt16(captured[0]), [16384, -16384])

    mic.close()
    mic.close()
    assert.equal(stream.track.stopped, 1)
    assert.equal(contexts[0].closes, 1)
    assert.equal(contexts[0].processors[0].onaudioprocess, null)
    contexts[0].processors[0].emit([0.25, 0.25])
    assert.equal(captured.length, 1)
})

test('browser microphone splits oversized capture buffers under the 256 KB wire limit', async () => {
    const ctx = createFakeAudioContext({ sampleRate: 24000 })
    const mic = createBrowserMicrophone({
        getUserMedia: async () => createFakeStream(),
        createAudioContext: () => ctx,
    })
    const captured = []
    await mic.open((pcm) => captured.push(pcm))
    // 140,000 samples = 280,000 bytes > 262,144 byte limit.
    ctx.processors[0].emit(new Float32Array(140_000).fill(0.25))
    assert.equal(captured.length, 2)
    assert.equal(captured[0].byteLength, limits.maxAudioFrameBytes)
    assert.equal(captured[1].byteLength, 280_000 - limits.maxAudioFrameBytes)
    mic.close()
})

test('closing the microphone while getUserMedia is pending stops the late stream without opening audio', async () => {
    const pending = Promise.withResolvers()
    const stream = createFakeStream()
    let contextCreated = 0
    const mic = createBrowserMicrophone({
        getUserMedia: () => pending.promise,
        createAudioContext: () => {
            contextCreated += 1
            return createFakeAudioContext()
        },
    })
    const opening = mic.open(() => {})
    mic.close()
    pending.resolve(stream)
    const outcome = await opening
    assert.equal(outcome, 'failed')
    assert.equal(stream.track.stopped, 1)
    assert.equal(contextCreated, 0)
})

test('browserAudioAvailable checks capability without invoking getUserMedia or AudioContext', () => {
    let mediaCalls = 0
    let contextCalls = 0
    assert.equal(
        browserAudioAvailable({
            getUserMedia: async () => {
                mediaCalls += 1
                return createFakeStream()
            },
            createAudioContext: () => {
                contextCalls += 1
                return createFakeAudioContext()
            },
        }),
        true,
    )
    assert.equal(mediaCalls, 0)
    assert.equal(contextCalls, 0)
    assert.equal(browserAudioAvailable({}), false)
})
