import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import {
    decodeUtf8,
    readSpeechMediaType,
    readTranscriptBytes,
    readTranscriptResponse,
    recordingAudioTypes,
    speakAudioMaxBytes,
    speakRequestMaxBytes,
    speakRequestOf,
    speechFormats,
    speechProblemMaxBytes,
    SpeechProblem,
    transcribeRecordingDefaultMaxBytes,
    transcribeRecordingMaxBytes,
    transcribeRecordingOf,
    transcriptMaxCharacters,
    transcriptResponseMaxBytes,
} from '../src/speech.ts'
import { handleSpeech, speechActions } from '../src/speechHandlers.ts'

const ids = {
    space: '11111111-1111-4111-8111-111111111111',
    otherSpace: '22222222-2222-4222-8222-222222222222',
    message: '33333333-3333-4333-8333-333333333333',
    connection: '44444444-4444-4444-8444-444444444444',
}

const base = `/api/spaces/${ids.space}/voice`
const scope = { account: 'member@example.com', space: ids.space }

const sessionUser = {
    userId: 'user-1',
    email: 'member@example.com',
    displayName: 'Member',
    spaces: [
        { id: ids.space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'member' },
        { id: ids.otherSpace, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

function problem(status, title, extra = {}) {
    return new Response(JSON.stringify({ status, title, ...extra }), {
        status,
        headers: { 'content-type': 'application/problem+json' },
    })
}

function audioResponse(bytes, contentType = 'audio/mpeg', extraHeaders = {}) {
    return new Response(bytes, {
        status: 200,
        headers: { 'content-type': contentType, ...extraHeaders },
    })
}

async function signedIn(routes, options = {}) {
    const mode = options.mode ?? 'browser'
    const store = options.store ?? (mode === 'device' ? memoryStore() : undefined)
    const calls = []
    const request = createApiTransport({
        mode,
        pageOrigin: mode === 'browser' ? 'https://example.com' : undefined,
        readAntiforgery: mode === 'browser' ? () => 'xsrf-token' : undefined,
        store,
        timeoutMs: options.timeoutMs,
        fetch: async (url, init) => {
            const parsed = new URL(url)
            const path = parsed.pathname + parsed.search
            if (path === '/api/antiforgery') {
                return new Response(null, { status: 204, headers: { 'set-cookie': 'XSRF-TOKEN=xsrf-token; Path=/' } })
            }
            if (path === '/api/sign-in') {
                return new Response(JSON.stringify(sessionUser), {
                    status: 200,
                    headers: { 'content-type': 'application/json', 'set-cookie': 'Session=sess-1; Path=/' },
                })
            }
            if (path === '/api/sign-out') {
                return new Response(null, { status: 204 })
            }
            if (path === '/api/native/session') {
                return Response.json({ accessToken: 'native-access-1', refreshToken: 'native-refresh-1', expiresIn: 600 })
            }
            const route = `${init.method} ${path}`
            const rawBody = init.body
            const jsonBody = typeof rawBody === 'string' && rawBody ? JSON.parse(rawBody) : undefined
            calls.push({
                route,
                headers: Object.fromEntries(init.headers.entries()),
                rawBody,
                body: jsonBody,
                credentials: init.credentials,
                redirect: init.redirect,
                hasDuplex: 'duplex' in init && init.duplex !== undefined,
                signal: init.signal,
            })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond({ route, init, body: jsonBody, rawBody, calls })
        },
    })
    await request('login', { address: 'https://example.com', email: 'member@example.com', password: 'secret-password' })
    return { request, calls, store }
}

test('speechActions match chat.read-aloud and chat.dictation in OpenAPI v1 and are registered', async () => {
    const inventory = JSON.parse(readFileSync(new URL('../../docs/migration/inventory.json', import.meta.url), 'utf8'))
    const readAloud = inventory.capabilities.find((item) => item.id === 'chat.read-aloud')
    const dictation = inventory.capabilities.find((item) => item.id === 'chat.dictation')
    assert.ok(readAloud)
    assert.ok(dictation)

    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const expectedOps = new Set([...readAloud.operations, ...dictation.operations])
    assert.deepEqual([...expectedOps].sort(), ['SpeakText', 'TranscribeRecording'])

    const contractRoutes = Object.entries(contract.paths)
        .flatMap(([path, methods]) =>
            Object.entries(methods)
                .filter(([, op]) => op && typeof op === 'object' && expectedOps.has(op.operationId))
                .map(([method]) => `${method.toUpperCase()} ${path.replace('{spaceId}', ids.space)}`),
        )
        .sort()
    assert.deepEqual(contractRoutes, [`POST ${base}/speak`, `POST ${base}/transcribe`])

    assert.deepEqual(speechActions, ['speakText', 'transcribeRecording'])
    for (const action of speechActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }

    const sampleAudio = new Uint8Array([0x49, 0x44, 0x33, 0x04])
    const recording = new Uint8Array([0x1a, 0x45, 0xdf, 0xa3])
    const { request, calls } = await signedIn({
        [`POST ${base}/speak`]: () => audioResponse(sampleAudio, 'audio/mpeg'),
        [`POST ${base}/transcribe`]: () => Response.json({ text: 'Hello from dictation.' }),
    })

    const spoken = await request('speakText', {
        ...scope,
        text: 'Hello aloud',
        voice: 'alloy',
        format: 'mp3',
        connectionId: ids.connection,
        model: 'tts-1',
    })
    assert.equal(spoken.format, 'mp3')
    assert.equal(spoken.contentType, 'audio/mpeg')
    assert.deepEqual(spoken.audio, sampleAudio)

    const transcript = await request('transcribeRecording', {
        ...scope,
        audio: recording,
        contentType: 'audio/webm; codecs=opus',
    })
    assert.deepEqual(transcript, { text: 'Hello from dictation.' })

    const executed = [...new Set(calls.map((call) => call.route))].sort()
    assert.deepEqual(executed, contractRoutes)

    const speakSchemaProps = new Set(Object.keys(contract.components.schemas.SpeakRequest.properties))
    const speakCall = calls.find((call) => call.route === `POST ${base}/speak`)
    for (const key of Object.keys(speakCall.body)) {
        assert.equal(speakSchemaProps.has(key), true, `unexpected SpeakRequest field: ${key}`)
    }
    const transcriptRequired = contract.components.schemas.TranscriptResponse.required
    assert.deepEqual(Object.keys(transcript).sort(), [...transcriptRequired].sort())
})

test('speakText handles message and sample payloads, auth modes, and server-chosen output formats', async () => {
    const mp3 = new Uint8Array([0xff, 0xfb, 0x90, 0x64])
    const wav = new Uint8Array(48).fill(0x11)
    const opus = new Uint8Array([0x4f, 0x67, 0x67, 0x53])
    const pcm = new Uint8Array([0x01, 0x02, 0x03, 0x04])

    // Browser mode: messageId read-aloud uses XSRF and include credentials; server format overrides requested format.
    const browser = await signedIn({
        [`POST ${base}/speak`]: ({ calls }) => {
            if (calls.length === 1) return audioResponse(wav, 'audio/wav')
            if (calls.length === 2) return audioResponse(opus, 'audio/ogg; codecs="opus"')
            return audioResponse(pcm, 'audio/pcm; rate=24000')
        },
    })

    const fromMessage = await browser.request('speakText', {
        ...scope,
        messageId: ids.message.toUpperCase(),
        format: 'MP3',
        voice: '  verse  ',
    })
    // Server returned WAV (e.g. Groq fallback) even though client asked for mp3.
    assert.equal(fromMessage.format, 'wav')
    assert.equal(fromMessage.contentType, 'audio/wav')
    assert.deepEqual(fromMessage.audio, wav)
    assert.deepEqual(browser.calls[0].body, {
        messageId: ids.message,
        voice: 'verse',
        format: 'mp3',
    })
    assert.equal(browser.calls[0].headers['content-type'], 'application/json')
    assert.equal(browser.calls[0].headers['x-xsrf-token'], 'xsrf-token')
    assert.equal(browser.calls[0].headers.authorization, undefined)
    assert.equal(browser.calls[0].credentials, 'include')
    assert.equal(browser.calls[0].redirect, 'manual')

    const opusResult = await browser.request('speakText', {
        ...scope,
        messageId: ids.message,
        format: 'opus',
        voice: '   ',
    })
    assert.equal(opusResult.format, 'opus')
    assert.equal(opusResult.contentType, 'audio/ogg; codecs=opus')
    assert.deepEqual(opusResult.audio, opus)
    assert.deepEqual(browser.calls[1].body, { messageId: ids.message, format: 'opus' })

    const pcmResult = await browser.request('speakText', {
        ...scope,
        messageId: ids.message,
        format: 'pcm',
    })
    assert.equal(pcmResult.format, 'pcm')
    assert.equal(pcmResult.contentType, 'audio/pcm')
    assert.deepEqual(pcmResult.audio, pcm)

    // Device mode: sample text with connectionId + model uses Bearer auth and omits XSRF/Cookie.
    const device = await signedIn(
        { [`POST ${base}/speak`]: () => audioResponse(mp3, 'audio/mpeg') },
        { mode: 'device' },
    )
    const sample = await device.request('speakText', {
        ...scope,
        text: '  Sample voice check.  ',
        connectionId: ids.connection.toUpperCase(),
        model: '  tts-1-hd  ',
        voice: 'nova',
        maxCharacters: 50,
    })
    assert.equal(sample.format, 'mp3')
    assert.equal(sample.contentType, 'audio/mpeg')
    assert.deepEqual(sample.audio, mp3)
    assert.deepEqual(device.calls[0].body, {
        text: 'Sample voice check.',
        voice: 'nova',
        connectionId: ids.connection,
        model: 'tts-1-hd',
    })
    assert.equal(device.calls[0].headers.authorization, 'Bearer native-access-1')
    assert.equal(device.calls[0].headers['x-xsrf-token'], undefined)
    assert.equal(device.calls[0].headers.cookie, undefined)
    assert.equal(device.calls[0].credentials, 'omit')
})

test('speakText validates inputs locally before sending and enforces request and audio response bounds', async () => {
    const unused = await signedIn({})
    const invalidInputs = [
        {},
        { messageId: ids.message, text: 'both' },
        { messageId: 'not-a-uuid' },
        { messageId: '00000000-0000-0000-0000-000000000000' },
        { messageId: ids.message, connectionId: ids.connection, model: 'tts-1' },
        { messageId: ids.message, model: 'tts-1' },
        { text: '' },
        { text: '   ' },
        { text: 123 },
        { text: 'bad\ud800surrogate' },
        { text: 'sample', connectionId: ids.connection },
        { text: 'sample', model: 'tts-1' },
        { text: 'sample', connectionId: '00000000-0000-0000-0000-000000000000', model: 'tts-1' },
        { text: 'sample', connectionId: ids.connection, model: '   ' },
        { text: 'sample', connectionId: ids.connection, model: 'm'.repeat(201) },
        { text: 'sample', voice: 'v'.repeat(201) },
        { text: 'sample', voice: 'bad\nvoice' },
        { text: 'sample', voice: '\ud800' },
        { text: 'sample', format: 'flac' },
        { text: 'sample', maxCharacters: 0 },
        { text: 'sample', maxCharacters: 1.5 },
        { text: 'sample', maxBytes: -1 },
        { text: 'sample', signal: {} },
    ]
    for (const bad of invalidInputs) {
        await assert.rejects(unused.request('speakText', { ...scope, ...bad }), SpeechProblem)
    }

    // maxCharacters enforcement (UTF-16 code units, matching Python _utf16).
    await assert.rejects(
        unused.request('speakText', { ...scope, text: 'hello world', maxCharacters: 5 }),
        (error) => error instanceof ApiError && error.status === 413 && /at most 5 characters/.test(error.message),
    )
    // Astral character counts as 2 UTF-16 code units.
    await assert.rejects(
        unused.request('speakText', { ...scope, text: '😀', maxCharacters: 1 }),
        (error) => error instanceof ApiError && error.status === 413,
    )

    // Serialized JSON body exceeding server 64 KiB cap fails before sending.
    await assert.rejects(
        unused.request('speakText', { ...scope, text: 'a'.repeat(speakRequestMaxBytes) }),
        (error) => error instanceof ApiError && error.status === 413,
    )
    assert.equal(unused.calls.length, 0)

    // Oversize declared Content-Length fails with 413 before pulling a single byte.
    for (const declared of [String(speakAudioMaxBytes + 1), '999999999999999999999']) {
        let pulled = false
        const host = await signedIn({
            [`POST ${base}/speak`]: () =>
                new Response(
                    new ReadableStream(
                        {
                            pull() {
                                pulled = true
                            },
                        },
                        { highWaterMark: 0 },
                    ),
                    {
                        status: 200,
                        headers: { 'content-type': 'audio/mpeg', 'content-length': declared },
                    },
                ),
        })
        await assert.rejects(
            host.request('speakText', { ...scope, messageId: ids.message }),
            (error) => error instanceof ApiError && error.status === 413 && /too large/.test(error.message),
        )
        assert.equal(pulled, false)
    }

    // Streamed body exceeding the full 64 MiB default cap cancels the reader without buffering past the limit.
    let cancelledFull = false
    let chunksFull = 0
    const oneMiB = new Uint8Array(1024 * 1024)
    const fullCapHost = await signedIn({
        [`POST ${base}/speak`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull(controller) {
                            chunksFull += 1
                            controller.enqueue(oneMiB)
                        },
                        cancel() {
                            cancelledFull = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                { status: 200, headers: { 'content-type': 'audio/mpeg' } },
            ),
    })
    await assert.rejects(
        fullCapHost.request('speakText', { ...scope, messageId: ids.message }),
        (error) => error instanceof ApiError && error.status === 413 && /too large/.test(error.message),
    )
    assert.equal(cancelledFull, true)
    assert.equal(chunksFull, 65)

    // Caller-narrowed maxBytes also stops and cancels an oversized stream early.
    let cancelledNarrow = false
    const narrowHost = await signedIn({
        [`POST ${base}/speak`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull(controller) {
                            controller.enqueue(new Uint8Array(1024))
                        },
                        cancel() {
                            cancelledNarrow = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                { status: 200, headers: { 'content-type': 'audio/wav' } },
            ),
    })
    await assert.rejects(
        narrowHost.request('speakText', { ...scope, messageId: ids.message, maxBytes: 1500 }),
        (error) => error instanceof ApiError && error.status === 413,
    )
    assert.equal(cancelledNarrow, true)

    // Caller maxBytes above speakAudioMaxBytes is clamped down to speakAudioMaxBytes.
    assert.equal(speakRequestOf({ messageId: ids.message, maxBytes: speakAudioMaxBytes * 2 }).maxBytes, speakAudioMaxBytes)

    // Reject invalid responses: wrong content type, wrong ogg codec, empty body, odd PCM, 204, 302 redirect.
    const badResponses = [
        [() => new Response('<html>bad</html>', { status: 200, headers: { 'content-type': 'text/html' } }), SpeechProblem],
        [() => Response.json({ text: 'not audio' }), SpeechProblem],
        [() => audioResponse(new Uint8Array([1, 2]), 'audio/ogg; codecs=vorbis'), SpeechProblem],
        [() => new Response(new Uint8Array([1, 2]), { status: 200 }), SpeechProblem],
        [() => audioResponse(new Uint8Array(0), 'audio/mpeg'), SpeechProblem],
        [() => audioResponse(new Uint8Array([1, 2, 3]), 'audio/pcm'), SpeechProblem],
        [() => new Response(null, { status: 204 }), SpeechProblem],
        [() => new Response(null, { status: 302, headers: { location: 'https://evil.example/audio' } }), ApiError],
    ]
    for (const [respond, ErrorType] of badResponses) {
        const host = await signedIn({ [`POST ${base}/speak`]: respond })
        await assert.rejects(host.request('speakText', { ...scope, messageId: ids.message }), ErrorType)
    }
})

test('transcribeRecording accepts every Python audio media type, slices subarrays cleanly, and bounds upload and response', async () => {
    // Subarray view into a larger backing ArrayBuffer must send ONLY the slice bytes.
    const backing = new Uint8Array([0xaa, 0xbb, 0x01, 0x02, 0x03, 0xcc, 0xdd])
    const slice = backing.subarray(2, 5)
    const browser = await signedIn({
        [`POST ${base}/transcribe`]: () => Response.json({ text: 'transcribed words', ignoredExtra: true }),
    })

    for (const mime of recordingAudioTypes) {
        const result = await browser.request('transcribeRecording', {
            ...scope,
            audio: slice,
            contentType: `${mime.toUpperCase()}; codecs=opus`,
        })
        assert.deepEqual(result, { text: 'transcribed words' })
        const last = browser.calls.at(-1)
        assert.equal(last.headers['content-type'], mime)
        assert.equal(last.headers['content-length'], '3')
        assert.equal(last.headers.accept, 'application/json')
        assert.equal(last.headers['x-xsrf-token'], 'xsrf-token')
        assert.equal(last.credentials, 'include')
        assert.equal(last.redirect, 'manual')
        assert.equal(last.hasDuplex, false)
        assert.equal(last.rawBody instanceof Uint8Array, true)
        assert.deepEqual(last.rawBody, new Uint8Array([0x01, 0x02, 0x03]))
    }

    // Device mode uses Bearer auth and accepts empty transcript string (silence).
    const device = await signedIn(
        { [`POST ${base}/transcribe`]: () => Response.json({ text: '' }) },
        { mode: 'device' },
    )
    const silent = await device.request('transcribeRecording', {
        ...scope,
        audio: new Uint8Array([0x01, 0x02]),
        contentType: 'audio/wav',
    })
    assert.deepEqual(silent, { text: '' })
    assert.equal(device.calls[0].headers.authorization, 'Bearer native-access-1')
    assert.equal(device.calls[0].headers['x-xsrf-token'], undefined)
    assert.equal(device.calls[0].credentials, 'omit')

    // Pre-send validation rejects bad inputs without hitting the network.
    const unused = await signedIn({})
    const badInputs = [
        { audio: new Uint8Array([1]), contentType: 'text/plain' },
        { audio: new Uint8Array([1]), contentType: 'audio/flac' },
        { audio: new Uint8Array([1]), contentType: 'audio/wav\r\nX-Injected: 1' },
        { audio: new Uint8Array([1]), contentType: '' },
        { audio: new Uint8Array(0), contentType: 'audio/wav' },
        { audio: 'not-bytes', contentType: 'audio/wav' },
        { audio: [1, 2, 3], contentType: 'audio/wav' },
        { audio: new Uint8Array([1]), contentType: 'audio/wav', maxBytes: 0 },
        { audio: new Uint8Array([1]), contentType: 'audio/wav', signal: { aborted: 'nope' } },
    ]
    for (const bad of badInputs) {
        await assert.rejects(unused.request('transcribeRecording', { ...scope, ...bad }), SpeechProblem)
    }

    // Oversize recording against caller limit, default 25 MiB cap, and hard 64 MiB cap fails with 413 before sending.
    await assert.rejects(
        unused.request('transcribeRecording', {
            ...scope,
            audio: new Uint8Array(1025),
            contentType: 'audio/webm',
            maxBytes: 1024,
        }),
        (error) => error instanceof ApiError && error.status === 413 && /1024 bytes/.test(error.message),
    )
    const fakeOverDefault = Object.create(Uint8Array.prototype, {
        byteLength: { value: transcribeRecordingDefaultMaxBytes + 1 },
    })
    assert.throws(
        () => transcribeRecordingOf({ audio: fakeOverDefault, contentType: 'audio/webm' }),
        (error) => error instanceof ApiError && error.status === 413,
    )
    const fakeOverHardCap = Object.create(Uint8Array.prototype, {
        byteLength: { value: transcribeRecordingMaxBytes + 1 },
    })
    assert.throws(
        () =>
            transcribeRecordingOf({
                audio: fakeOverHardCap,
                contentType: 'audio/webm',
                maxBytes: transcribeRecordingMaxBytes * 2,
            }),
        (error) => error instanceof ApiError && error.status === 413,
    )
    assert.equal(unused.calls.length, 0)

    // Oversize declared Content-Length on transcript response fails with 413 before reading.
    let pulledDeclared = false
    const declaredHost = await signedIn({
        [`POST ${base}/transcribe`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull() {
                            pulledDeclared = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                {
                    status: 200,
                    headers: {
                        'content-type': 'application/json',
                        'content-length': String(transcriptResponseMaxBytes + 1),
                    },
                },
            ),
    })
    await assert.rejects(
        declaredHost.request('transcribeRecording', {
            ...scope,
            audio: new Uint8Array([1, 2, 3]),
            contentType: 'audio/wav',
        }),
        (error) => error instanceof ApiError && error.status === 413,
    )
    assert.equal(pulledDeclared, false)

    // Oversize streamed transcript JSON without Content-Length cancels reader and fails with 413.
    let cancelledStream = false
    const halfMiB = new Uint8Array(512 * 1024).fill(0x61)
    const streamedHost = await signedIn({
        [`POST ${base}/transcribe`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull(controller) {
                            controller.enqueue(halfMiB)
                        },
                        cancel() {
                            cancelledStream = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                { status: 200, headers: { 'content-type': 'application/json' } },
            ),
    })
    await assert.rejects(
        streamedHost.request('transcribeRecording', {
            ...scope,
            audio: new Uint8Array([1, 2, 3]),
            contentType: 'audio/wav',
        }),
        (error) => error instanceof ApiError && error.status === 413,
    )
    assert.equal(cancelledStream, true)

    // Transcript exceeding 1,000,000 characters fails with 413.
    assert.throws(
        () => readTranscriptResponse({ text: 'a'.repeat(transcriptMaxCharacters + 1) }),
        (error) => error instanceof ApiError && error.status === 413,
    )

    // Malformed, non-JSON, secret-bearing, invalid UTF-8, 204, and 3xx transcript responses fail closed.
    const badTranscriptResponses = [
        [() => new Response('<html>oops</html>', { status: 200, headers: { 'content-type': 'text/html' } }), SpeechProblem],
        [() => new Response('not-json', { status: 200, headers: { 'content-type': 'application/json' } }), SpeechProblem],
        [() => new Response(new Uint8Array([0xff, 0xfe]), { status: 200, headers: { 'content-type': 'application/json' } }), SpeechProblem],
        [() => Response.json({ wrong: 'shape' }), SpeechProblem],
        [() => Response.json({ text: 42 }), SpeechProblem],
        [() => Response.json({ text: 'ok', apiKey: 'leaked' }), SpeechProblem],
        [() => Response.json({ text: 'ok', token: 'leaked' }), SpeechProblem],
        [() => new Response(null, { status: 204 }), SpeechProblem],
        [() => new Response(null, { status: 302, headers: { location: 'https://evil.example/' } }), ApiError],
    ]
    for (const [respond, ErrorType] of badTranscriptResponses) {
        const host = await signedIn({ [`POST ${base}/transcribe`]: respond })
        await assert.rejects(
            host.request('transcribeRecording', {
                ...scope,
                audio: new Uint8Array([1, 2]),
                contentType: 'audio/wav',
            }),
            ErrorType,
        )
    }
})

test('cancellation, timeouts, and session or space changes abort cleanly for both actions', async () => {
    // Pre-aborted signal rejects before any network call.
    const aborted = new AbortController()
    aborted.abort()
    const noSend = await signedIn({})
    await assert.rejects(
        noSend.request('speakText', { ...scope, messageId: ids.message, signal: aborted.signal }),
        (error) => error instanceof Error && error.name === 'AbortError',
    )
    await assert.rejects(
        noSend.request('transcribeRecording', {
            ...scope,
            audio: new Uint8Array([1, 2]),
            contentType: 'audio/wav',
            signal: aborted.signal,
        }),
        (error) => error instanceof Error && error.name === 'AbortError',
    )
    assert.equal(noSend.calls.length, 0)

    // In-flight cancellation during response wait aborts fetch and returns AbortError.
    for (const [action, route, args] of [
        ['speakText', `POST ${base}/speak`, { messageId: ids.message }],
        ['transcribeRecording', `POST ${base}/transcribe`, { audio: new Uint8Array([1, 2]), contentType: 'audio/wav' }],
    ]) {
        const controller = new AbortController()
        let arrived
        const ready = new Promise((resolve) => {
            arrived = resolve
        })
        const host = await signedIn({
            [route]: ({ init }) =>
                new Promise((_, reject) => {
                    arrived()
                    init.signal.addEventListener('abort', () => {
                        const err = new Error('aborted')
                        err.name = 'AbortError'
                        reject(err)
                    })
                }),
        })
        const pending = host.request(action, { ...scope, ...args, signal: controller.signal })
        await ready
        controller.abort()
        await assert.rejects(pending, (error) => error instanceof Error && error.name === 'AbortError')
    }

    // In-flight cancellation while streaming speakText audio cancels the body stream.
    const streamAbort = new AbortController()
    let streamCancelled = false
    let firstPulled
    const pulledOnce = new Promise((resolve) => {
        firstPulled = resolve
    })
    const streamingHost = await signedIn({
        [`POST ${base}/speak`]: () => {
            let sent = false
            return new Response(
                new ReadableStream(
                    {
                        pull(controller) {
                            if (!sent) {
                                sent = true
                                controller.enqueue(new Uint8Array([1, 2, 3, 4]))
                                firstPulled()
                                return
                            }
                            return new Promise(() => {})
                        },
                        cancel() {
                            streamCancelled = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                { status: 200, headers: { 'content-type': 'audio/mpeg' } },
            )
        },
    })
    const streamingPending = streamingHost.request('speakText', {
        ...scope,
        messageId: ids.message,
        signal: streamAbort.signal,
    })
    await pulledOnce
    streamAbort.abort()
    await assert.rejects(streamingPending, (error) => error instanceof Error && error.name === 'AbortError')
    assert.equal(streamCancelled, true)

    // Timeout produces ApiError(0, 'The request ran out of time.') with zero retries.
    const timed = await signedIn(
        {
            [`POST ${base}/speak`]: ({ init }) =>
                new Promise((_, reject) => {
                    init.signal.addEventListener('abort', () => {
                        const err = new Error('aborted')
                        err.name = 'AbortError'
                        reject(err)
                    })
                }),
        },
        { timeoutMs: 25 },
    )
    await assert.rejects(
        timed.request('speakText', { ...scope, messageId: ids.message }),
        (error) => error instanceof ApiError && error.status === 0 && /ran out of time/.test(error.message),
    )
    assert.equal(timed.calls.length, 1)

    // Active-space enforcement blocks requests for another space without switching spaces.
    const boundHost = await signedIn({
        [`GET /api/spaces/${ids.space}/bots`]: () => Response.json([]),
    })
    await boundHost.request('bots', scope)
    await assert.rejects(
        boundHost.request('speakText', { account: scope.account, space: ids.otherSpace, messageId: ids.message }),
        /another space/,
    )
    await assert.rejects(
        boundHost.request('transcribeRecording', {
            account: scope.account,
            space: ids.otherSpace,
            audio: new Uint8Array([1, 2]),
            contentType: 'audio/wav',
        }),
        /another space/,
    )
    assert.equal(boundHost.calls.filter((call) => call.route.includes('/voice/')).length, 0)

    // Signing out or switching spaces mid-flight aborts the request and rejects with session changed.
    for (const [action, route, args, trigger] of [
        ['speakText', `POST ${base}/speak`, { messageId: ids.message }, 'logout'],
        [
            'transcribeRecording',
            `POST ${base}/transcribe`,
            { audio: new Uint8Array([1, 2]), contentType: 'audio/wav' },
            'switchSpace',
        ],
    ]) {
        let reached
        let sawAbort = false
        const arrived = new Promise((resolve) => {
            reached = resolve
        })
        const host = await signedIn({
            [`GET /api/spaces/${ids.otherSpace}/bots`]: () => Response.json([]),
            [route]: ({ init }) =>
                new Promise((_, reject) => {
                    reached()
                    init.signal.addEventListener('abort', () => {
                        sawAbort = true
                        const err = new Error('aborted')
                        err.name = 'AbortError'
                        reject(err)
                    })
                }),
        })
        const pending = host.request(action, { ...scope, ...args })
        await arrived
        if (trigger === 'logout') await host.request('logout')
        else await host.request('bots', { account: scope.account, space: ids.otherSpace })
        await assert.rejects(pending, /session changed/)
        assert.equal(sawAbort, true)
    }

    // Scope change during body read rejects instead of returning audio to the new session.
    let currentScope = {
        origin: 'https://example.com',
        userId: 'user-1',
        email: 'member@example.com',
        spaceId: ids.space,
        generation: 1,
    }
    const staleBodyGateway = {
        scope: () => currentScope,
        onReset: () => () => {},
        authorize: async () => ({ bearer: 'tok', cookie: null, antiforgery: null, credentials: 'omit' }),
        fetch: async () => ({
            ok: true,
            status: 200,
            type: 'basic',
            headers: new Headers({ 'content-type': 'audio/mpeg' }),
            text: async () => '',
            bytes: async () => {
                currentScope = { ...currentScope, generation: 2 }
                return new Uint8Array([1, 2, 3])
            },
        }),
    }
    await assert.rejects(
        handleSpeech(staleBodyGateway, 'speakText', { messageId: ids.message }),
        /session changed/,
    )
})

test('speech transport never retries failures, never persists audio or text, and bounds error bodies', async () => {
    const store = memoryStore()
    const writes = []
    const trackedStore = {
        get: (key) => store.get(key),
        set: async (key, value) => {
            writes.push({ key, value })
            await store.set(key, value)
        },
        remove: (key) => store.remove(key),
    }

    const secretWords = 'private spoken draft 948271'
    const transcriptWords = 'private dictated note 519204'
    const device = await signedIn(
        {
            [`POST ${base}/speak`]: () => audioResponse(new Uint8Array([0x01, 0x02, 0x03]), 'audio/mpeg'),
            [`POST ${base}/transcribe`]: () => Response.json({ text: transcriptWords }),
        },
        { mode: 'device', store: trackedStore },
    )
    const writesAfterLogin = writes.length

    await device.request('speakText', { ...scope, text: secretWords })
    await device.request('transcribeRecording', {
        ...scope,
        audio: new Uint8Array([0x09, 0x08]),
        contentType: 'audio/ogg',
    })
    // Zero persistence writes during speak or transcribe.
    assert.equal(writes.length, writesAfterLogin)
    assert.equal(JSON.stringify(writes).includes(secretWords), false)
    assert.equal(JSON.stringify(writes).includes(transcriptWords), false)

    // No retries across 400, 401, 403, 404, 409, 413, 429, 500, 502, 503, and TypeError.
    const failureCases = [
        [() => problem(400, 'Give text to read aloud.'), 400, 'Give text to read aloud.'],
        [() => problem(401, 'Sign in again.'), 401, 'Sign in again.'],
        [() => new Response(null, { status: 403 }), 403, 'You cannot read replies aloud in this space.'],
        [() => problem(404, 'That message is not here.'), 404, 'That message is not here.'],
        [() => problem(409, 'No model is available for speak in this space.'), 409, 'No model is available for speak in this space.'],
        [() => problem(413, 'Text to read aloud may be at most 8000 characters.'), 413, 'Text to read aloud may be at most 8000 characters.'],
        [() => new Response(null, { status: 429 }), 429, 'The server refused the request (429).'],
        [() => new Response(null, { status: 500 }), 500, 'The server refused the request (500).'],
        [() => problem(502, 'The speech provider could not be reached.'), 502, 'The speech provider could not be reached.'],
        [() => new Response(null, { status: 503 }), 503, 'The server refused the request (503).'],
        [() => Promise.reject(new TypeError('network down')), 0, 'Couldn’t connect. Try again.'],
    ]
    for (const [respond, status, message] of failureCases) {
        const host = await signedIn({ [`POST ${base}/speak`]: respond })
        await assert.rejects(
            host.request('speakText', { ...scope, messageId: ids.message }),
            (error) => error instanceof ApiError && error.status === status && error.message === message,
        )
        assert.equal(host.calls.length, 1, `status ${status} must not retry`)
    }

    // Oversize error body falls back cleanly to status message without buffering past speechProblemMaxBytes.
    let problemPulled = false
    const hugeProblem = await signedIn({
        [`POST ${base}/transcribe`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull() {
                            problemPulled = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                {
                    status: 502,
                    headers: {
                        'content-type': 'application/problem+json',
                        'content-length': String(speechProblemMaxBytes + 1),
                    },
                },
            ),
    })
    await assert.rejects(
        hugeProblem.request('transcribeRecording', {
            ...scope,
            audio: new Uint8Array([1, 2]),
            contentType: 'audio/wav',
        }),
        (error) => error instanceof ApiError && error.status === 502 && /502/.test(error.message),
    )
    assert.equal(problemPulled, false)
    assert.equal(hugeProblem.calls.length, 1)

    // Pure-JS UTF-8 fallback works when TextDecoder is unavailable and rejects malformed UTF-8.
    const savedDecoder = globalThis.TextDecoder
    try {
        globalThis.TextDecoder = undefined
        const encoded = new Uint8Array([0x7b, 0x22, 0x74, 0x65, 0x78, 0x74, 0x22, 0x3a, 0x22, 0x68, 0x69, 0x20, 0xf0, 0x9f, 0x98, 0x80, 0x22, 0x7d])
        assert.deepEqual(readTranscriptBytes(encoded), { text: 'hi 😀' })
        assert.throws(() => decodeUtf8(new Uint8Array([0xc0, 0xaf]), () => new SpeechProblem('bad')), SpeechProblem)
    } finally {
        globalThis.TextDecoder = savedDecoder
    }

    // Unknown action in handleSpeech rejects cleanly.
    const unusedGateway = {
        scope: () => null,
        onReset: () => () => {},
        authorize: async () => null,
        fetch: async () => {
            throw new Error('unexpected fetch')
        },
    }
    await assert.rejects(handleSpeech(unusedGateway, 'unknownSpeechAction', {}), /no HTTP mapping/)
    assert.deepEqual(speechFormats, ['mp3', 'wav', 'opus', 'pcm'])
    assert.deepEqual(readSpeechMediaType('audio/ogg'), { format: 'opus', contentType: 'audio/ogg; codecs=opus' })

    // Authorize edge cases: abort during pending authorize, null auth -> 401, missing XSRF, device cookie fallback.
    const validScope = {
        origin: 'https://example.com',
        userId: 'user-1',
        email: 'member@example.com',
        spaceId: ids.space,
        generation: 1,
    }
    let fetchCount = 0
    const authAbort = new AbortController()
    let authStarted
    const waitingAuth = new Promise((resolve) => {
        authStarted = resolve
    })
    const pendingAuth = handleSpeech(
        {
            scope: () => validScope,
            onReset: () => () => {},
            authorize: () => {
                authStarted()
                return new Promise(() => {})
            },
            fetch: async () => {
                fetchCount += 1
                throw new Error('must not fetch')
            },
        },
        'speakText',
        { messageId: ids.message, signal: authAbort.signal },
    )
    await waitingAuth
    authAbort.abort()
    await assert.rejects(pendingAuth, (error) => error instanceof Error && error.name === 'AbortError')
    assert.equal(fetchCount, 0)

    await assert.rejects(
        handleSpeech(
            {
                scope: () => validScope,
                onReset: () => () => {},
                authorize: async () => null,
                fetch: async () => {
                    fetchCount += 1
                    throw new Error('must not fetch')
                },
            },
            'transcribeRecording',
            { audio: new Uint8Array([1, 2]), contentType: 'audio/wav' },
        ),
        (error) => error instanceof ApiError && error.status === 401,
    )
    await assert.rejects(
        handleSpeech(
            {
                scope: () => validScope,
                onReset: () => () => {},
                authorize: async () => ({ bearer: null, cookie: null, antiforgery: null, credentials: 'include' }),
                fetch: async () => {
                    fetchCount += 1
                    throw new Error('must not fetch')
                },
            },
            'speakText',
            { messageId: ids.message },
        ),
        /request token/,
    )
    assert.equal(fetchCount, 0)

    let cookieHeaders
    const cookieFallback = await handleSpeech(
        {
            scope: () => validScope,
            onReset: () => () => {},
            authorize: async () => ({
                bearer: null,
                cookie: 'Session=cookie-1',
                antiforgery: 'xsrf-1',
                credentials: 'omit',
            }),
            fetch: async (_url, init) => {
                cookieHeaders = Object.fromEntries(init.headers.entries())
                const payload = new TextEncoder().encode(JSON.stringify({ text: 'cookie ok' }))
                return {
                    ok: true,
                    status: 200,
                    type: 'basic',
                    headers: new Headers({ 'content-type': 'application/json; charset=utf-8' }),
                    text: async () => '',
                    bytes: async () => payload,
                }
            },
        },
        'transcribeRecording',
        { audio: new Uint8Array([1, 2]), contentType: 'audio/wav' },
    )
    assert.deepEqual(cookieFallback, { text: 'cookie ok' })
    assert.equal(cookieHeaders['x-xsrf-token'], 'xsrf-1')
    assert.equal(cookieHeaders.cookie, 'Session=cookie-1')
    assert.equal(cookieHeaders.authorization, undefined)

    // Multi-byte UTF-8 body cap check also works without TextEncoder.
    const savedEncoder = globalThis.TextEncoder
    try {
        globalThis.TextEncoder = undefined
        assert.throws(
            () => speakRequestOf({ text: 'é'.repeat(33_000) }),
            (error) => error instanceof ApiError && error.status === 413,
        )
    } finally {
        globalThis.TextEncoder = savedEncoder
    }

    // Streamed oversize problem body cancels reader and falls back to plain status ApiError.
    let problemCancelled = false
    const streamedProblem = await signedIn({
        [`POST ${base}/transcribe`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull(controller) {
                            controller.enqueue(new Uint8Array(40_000).fill(0x20))
                        },
                        cancel() {
                            problemCancelled = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                { status: 413, headers: { 'content-type': 'application/problem+json' } },
            ),
    })
    await assert.rejects(
        streamedProblem.request('transcribeRecording', {
            ...scope,
            audio: new Uint8Array([1, 2]),
            contentType: 'audio/wav',
        }),
        (error) => error instanceof ApiError && error.status === 413 && /too large/.test(error.message),
    )
    assert.equal(problemCancelled, true)
})
