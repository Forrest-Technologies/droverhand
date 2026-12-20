import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import {
    avatarKeyMaxLength,
    liveSampleBitsPerSample,
    liveSampleChannels,
    liveSampleMaxBytes,
    liveSampleRateHz,
    StaleAvatarSettings,
    StaleVoiceSettings,
    voiceSettingsOf,
    VoiceSettingsProblem,
} from '../src/voiceSettings.ts'
import {
    handleVoiceSettings,
    voiceSettingsActions,
    voiceSettingsWrites,
} from '../src/voiceSettingsHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    speechConnection: '22222222-2222-4222-8222-222222222222',
    liveConnection: '33333333-3333-4333-8333-333333333333',
    altConnection: '44444444-4444-4444-8444-444444444444',
}

const base = `/api/spaces/${ids.space}/voice`
const scope = { account: 'owner@example.com', space: ids.space }
const simliKey = `simli-${crypto.randomUUID()}`
const talkingKey = `talking-${crypto.randomUUID()}`

const listenChoice = { connectionId: ids.speechConnection, model: 'whisper-1', voice: null }
const speakChoice = { connectionId: ids.speechConnection, model: 'tts-1', voice: 'alloy' }
const liveChoice = { connectionId: ids.liveConnection, model: 'gemini-live', voice: 'Kore' }
const altLiveChoice = { connectionId: ids.altConnection, model: 'gpt-realtime', voice: 'marin' }

function wireOptions(overrides = {}) {
    return {
        listen: {
            sources: [
                {
                    connectionId: ids.speechConnection,
                    connectionName: 'Speech',
                    model: 'whisper-1',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
                {
                    connectionId: null,
                    connectionName: 'This server',
                    model: 'server-stt',
                    isServer: true,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.speechConnection,
                connectionName: 'Speech',
                model: 'whisper-1',
                voice: null,
                isServer: false,
                isPrivateAddress: false,
                automatic: true,
            },
        },
        speak: {
            sources: [
                {
                    connectionId: ids.speechConnection,
                    connectionName: 'Speech',
                    model: 'tts-1',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.speechConnection,
                connectionName: 'Speech',
                model: 'tts-1',
                voice: 'alloy',
                isServer: false,
                isPrivateAddress: false,
                automatic: false,
            },
        },
        live: {
            sources: [
                {
                    connectionId: ids.liveConnection,
                    connectionName: 'Realtime',
                    model: 'gemini-live',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
                {
                    connectionId: ids.altConnection,
                    connectionName: 'Backup Live',
                    model: 'gpt-realtime',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.liveConnection,
                connectionName: 'Realtime',
                model: 'gemini-live',
                voice: 'Kore',
                isServer: false,
                isPrivateAddress: false,
                automatic: false,
            },
        },
        cellular: null,
        limits: {
            maxRecordingBytes: 25 * 1024 * 1024,
            maxReadAloudCharacters: 4000,
            maxCallMinutes: 15,
        },
        ...overrides,
    }
}

function slotWith(choice, automatic = false) {
    return {
        sources: [],
        selected: choice
            ? {
                  connectionId: choice.connectionId,
                  connectionName: 'Connection',
                  model: choice.model,
                  voice: choice.voice,
                  isServer: false,
                  isPrivateAddress: false,
                  automatic,
              }
            : null,
    }
}

function pcmResponse(bytes, headers = {}) {
    return new Response(bytes, {
        status: 200,
        headers: {
            'content-type': 'audio/pcm',
            'cache-control': 'no-store',
            'x-content-type-options': 'nosniff',
            ...headers,
        },
    })
}

function problem(status, title, extras = {}) {
    return Response.json(
        { title, ...extras },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

function sessionPayload(role = 'admin') {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role },
        ],
    }
}

async function signedIn(routes, options = {}) {
    const calls = []
    const mode = options.mode ?? 'browser'
    const store = mode === 'device' ? (options.store ?? memoryStore()) : undefined
    const request = createApiTransport({
        mode,
        store,
        timeoutMs: options.timeoutMs,
        readAntiforgery: mode === 'browser' ? () => 'xsrf-token' : undefined,
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') {
                return new Response(null, {
                    status: 204,
                    headers: { 'set-cookie': 'XSRF-TOKEN=xsrf-token; Path=/; Secure' },
                })
            }
            if (path === '/api/sign-in') {
                return Response.json(sessionPayload(options.role ?? 'admin'))
            }
            if (path === '/api/native/session') {
                return Response.json({ accessToken: 'native-access-1', refreshToken: 'native-refresh-1', expiresIn: 600 })
            }
            const route = `${init.method} ${path}`
            const rawBody = typeof init.body === 'string' ? init.body : undefined
            calls.push({
                route,
                headers: Object.fromEntries(init.headers.entries()),
                rawBody,
                body: rawBody === undefined ? undefined : JSON.parse(rawBody),
                signal: init.signal,
            })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond({ route, init, body: rawBody === undefined ? undefined : JSON.parse(rawBody), calls })
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls, store }
}

test('the eight actions match the eight space.voice-avatars operations in OpenAPI v1', async () => {
    const inventory = JSON.parse(readFileSync(new URL('../../docs/migration/inventory.json', import.meta.url), 'utf8'))
    const capability = inventory.capabilities.find((item) => item.id === 'space.voice-avatars')
    assert.ok(capability)
    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const expectedOps = new Set(capability.operations)
    const contractRoutes = Object.entries(contract.paths)
        .flatMap(([path, methods]) =>
            Object.entries(methods)
                .filter(([, op]) => op && typeof op === 'object' && expectedOps.has(op.operationId))
                .map(([method]) => `${method.toUpperCase()} ${path.replace('{spaceId}', ids.space)}`),
        )
        .sort()
    assert.equal(contractRoutes.length, 8)
    assert.equal(voiceSettingsActions.length, 8)
    for (const action of voiceSettingsActions) assert.ok(implementedActions.includes(action), action)

    const sampleBytes = new Uint8Array([0x10, 0x00, 0x20, 0x00, 0x30, 0x00])
    const { request, calls } = await signedIn({
        [`GET ${base}/options`]: () => Response.json(wireOptions()),
        [`PUT ${base}/settings`]: () => Response.json(wireOptions({ listen: slotWith(listenChoice) })),
        [`POST ${base}/live-sample`]: () => pcmResponse(sampleBytes),
        [`GET ${base}/simli`]: () => Response.json({ available: true, connected: false }),
        [`PUT ${base}/simli/key`]: () => Response.json({ available: true, connected: true }),
        [`DELETE ${base}/simli/key`]: () => Response.json({ available: true, connected: false }),
        [`GET ${base}/talking-avatar`]: () => Response.json({ available: true, connected: false }),
        [`PUT ${base}/talking-avatar/key`]: () => Response.json({ available: true, connected: true }),
        [`DELETE ${base}/talking-avatar/key`]: () => Response.json({ available: true, connected: false }),
    })

    const initial = await request('voiceOptions', scope)
    const previous = voiceSettingsOf(initial)
    assert.deepEqual(previous, { listen: null, speak: speakChoice, live: liveChoice })

    await request('saveVoiceSettings', { ...scope, previous, edits: { listen: listenChoice } })
    const sample = await request('sampleLiveVoice', { ...scope, choice: liveChoice })
    assert.equal(sample.contentType, 'audio/pcm')
    assert.equal(sample.sampleRateHz, liveSampleRateHz)
    assert.equal(sample.channels, liveSampleChannels)
    assert.equal(sample.bitsPerSample, liveSampleBitsPerSample)
    assert.deepEqual(sample.audio, sampleBytes)

    assert.deepEqual(await request('simliSettings', scope), { available: true, connected: false })
    assert.deepEqual(await request('saveSimliKey', { ...scope, apiKey: simliKey }), { available: true, connected: true })
    assert.deepEqual(await request('deleteSimliKey', scope), { available: true, connected: false })
    assert.deepEqual(await request('talkingAvatarSettings', scope), { available: true, connected: false })
    assert.deepEqual(await request('saveTalkingAvatarKey', { ...scope, apiKey: talkingKey }), {
        available: true,
        connected: true,
    })
    assert.deepEqual(await request('deleteTalkingAvatarKey', scope), { available: true, connected: false })

    const executed = [...new Set(calls.map((call) => call.route).filter((route) => route !== `GET ${base}/options`))].sort()
    assert.deepEqual(executed, contractRoutes)

    // SaveVoiceSettings sends exactly the required contract fields.
    const settingsFields = contract.components.schemas.VoiceSettingsRequest.required
    const putSettings = calls.find((call) => call.route === `PUT ${base}/settings`)
    assert.deepEqual(Object.keys(putSettings.body).sort(), [...settingsFields].sort())
    assert.deepEqual(calls.find((call) => call.route === `PUT ${base}/simli/key`).body, { apiKey: simliKey })
    assert.deepEqual(calls.find((call) => call.route === `PUT ${base}/talking-avatar/key`).body, { apiKey: talkingKey })
})

test('saveVoiceSettings merges over unedited server changes, normalizes inputs, and refuses stale writes', async () => {
    // Another admin changed `live` while this admin edited `speak`: unedited `live` is preserved.
    const currentWithOtherEdit = wireOptions({ live: slotWith(altLiveChoice) })
    const { request, calls } = await signedIn({
        [`GET ${base}/options`]: () => Response.json(currentWithOtherEdit),
        [`PUT ${base}/settings`]: ({ body }) =>
            Response.json(
                wireOptions({
                    listen: slotWith(body.listen),
                    speak: slotWith(body.speak),
                    live: slotWith(body.live),
                }),
            ),
    })
    const previous = { listen: null, speak: speakChoice, live: liveChoice }
    const saved = await request('saveVoiceSettings', {
        ...scope,
        previous,
        edits: {
            speak: {
                connectionId: ids.speechConnection.toUpperCase(),
                model: '  tts-1  ',
                voice: '  verse  ',
            },
        },
    })
    const put = calls.find((call) => call.route === `PUT ${base}/settings`)
    assert.deepEqual(put.body, {
        listen: null,
        speak: { connectionId: ids.speechConnection, model: 'tts-1', voice: 'verse' },
        live: altLiveChoice,
    })
    assert.equal(saved.speak.selected.voice, 'verse')
    assert.equal(saved.live.selected.model, 'gpt-realtime')

    // Clearing a slot to null returns it to automatic server selection.
    await request('saveVoiceSettings', {
        ...scope,
        previous: { listen: null, speak: speakChoice, live: altLiveChoice },
        edits: { speak: null },
    })
    assert.deepEqual(calls.at(-1).body, { listen: null, speak: null, live: altLiveChoice })

    // Editing a slot that another admin already changed to a different value is refused before PUT.
    const staleHost = await signedIn({
        [`GET ${base}/options`]: () => Response.json(wireOptions({ live: slotWith(altLiveChoice) })),
    })
    await assert.rejects(
        staleHost.request('saveVoiceSettings', {
            ...scope,
            previous: { listen: null, speak: speakChoice, live: liveChoice },
            edits: { live: null },
        }),
        (error) => {
            assert.ok(error instanceof StaleVoiceSettings)
            assert.deepEqual(error.fields, ['live'])
            assert.equal(error.current.live.selected.model, 'gpt-realtime')
            return true
        },
    )
    assert.deepEqual(staleHost.calls.map((call) => call.route), [`GET ${base}/options`])

    // Convergent edit (another admin chose the same value) is allowed.
    const convergentHost = await signedIn({
        [`GET ${base}/options`]: () => Response.json(wireOptions({ live: slotWith(altLiveChoice) })),
        [`PUT ${base}/settings`]: () => Response.json(wireOptions({ live: slotWith(altLiveChoice) })),
    })
    await convergentHost.request('saveVoiceSettings', {
        ...scope,
        previous: { listen: null, speak: speakChoice, live: liveChoice },
        edits: { live: altLiveChoice },
    })
    assert.equal(convergentHost.calls.filter((call) => call.route === `PUT ${base}/settings`).length, 1)
})

test('sampleLiveVoice handles omitted body, explicit choice, device bearer auth, and strict response bounds', async () => {
    const pcm = new Uint8Array(1024)
    pcm.fill(0x2a)

    // Omitted choice sends POST without a JSON body or Content-Type header.
    const browser = await signedIn({
        [`POST ${base}/live-sample`]: () => pcmResponse(pcm, { 'content-type': 'audio/pcm; rate=24000' }),
    })
    const automatic = await browser.request('sampleLiveVoice', scope)
    assert.deepEqual(automatic.audio, pcm)
    assert.equal(browser.calls[0].rawBody, undefined)
    assert.equal(browser.calls[0].headers['content-type'], undefined)
    assert.equal(browser.calls[0].headers.accept, 'audio/pcm')
    assert.equal(browser.calls[0].headers['x-xsrf-token'], 'xsrf-token')

    // Explicit choice sends JSON body; device mode sends Bearer and omits XSRF/Cookie.
    const device = await signedIn(
        { [`POST ${base}/live-sample`]: () => pcmResponse(pcm) },
        { mode: 'device' },
    )
    const explicit = await device.request('sampleLiveVoice', {
        ...scope,
        choice: { connectionId: ids.liveConnection.toUpperCase(), model: ' gemini-live ', voice: ' Kore ' },
    })
    assert.deepEqual(explicit.audio, pcm)
    assert.deepEqual(device.calls[0].body, {
        connectionId: ids.liveConnection,
        model: 'gemini-live',
        voice: 'Kore',
    })
    assert.equal(device.calls[0].headers['content-type'], 'application/json')
    assert.equal(device.calls[0].headers.authorization, 'Bearer native-access-1')
    assert.equal(device.calls[0].headers['x-xsrf-token'], undefined)
    assert.equal(device.calls[0].headers.cookie, undefined)

    // Exact maximum size (384,000 bytes) succeeds.
    const exactMax = new Uint8Array(liveSampleMaxBytes)
    const atLimit = await signedIn({
        [`POST ${base}/live-sample`]: () =>
            pcmResponse(exactMax, { 'content-length': String(liveSampleMaxBytes) }),
    })
    const full = await atLimit.request('sampleLiveVoice', scope)
    assert.equal(full.audio.byteLength, liveSampleMaxBytes)

    // Oversize declared Content-Length fails with 413 before streaming the body.
    let pulledDeclared = false
    const declaredTooBig = await signedIn({
        [`POST ${base}/live-sample`]: () =>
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
                        'content-type': 'audio/pcm',
                        'content-length': String(liveSampleMaxBytes + 2),
                    },
                },
            ),
    })
    await assert.rejects(
        declaredTooBig.request('sampleLiveVoice', scope),
        (error) => error instanceof ApiError && error.status === 413 && /too large/.test(error.message),
    )
    assert.equal(pulledDeclared, false)

    // Oversize streamed body without Content-Length cancels reader and fails with 413.
    let cancelledStream = false
    let sentChunks = 0
    const streamedTooBig = await signedIn({
        [`POST ${base}/live-sample`]: () =>
            new Response(
                new ReadableStream(
                    {
                        pull(controller) {
                            sentChunks += 1
                            controller.enqueue(new Uint8Array(100_000))
                        },
                        cancel() {
                            cancelledStream = true
                        },
                    },
                    { highWaterMark: 0 },
                ),
                {
                    status: 200,
                    headers: { 'content-type': 'audio/pcm' },
                },
            ),
    })
    await assert.rejects(
        streamedTooBig.request('sampleLiveVoice', scope),
        (error) => error instanceof ApiError && error.status === 413 && /too large/.test(error.message),
    )
    assert.equal(cancelledStream, true)
    assert.equal(sentChunks, 4)

    // Reject wrong content-type, empty audio, odd PCM length, 204, and 3xx redirects.
    const badResponses = [
        [() => new Response(pcm, { status: 200, headers: { 'content-type': 'audio/mpeg' } }), VoiceSettingsProblem],
        [() => new Response('<html>nope</html>', { status: 200, headers: { 'content-type': 'text/html' } }), VoiceSettingsProblem],
        [() => pcmResponse(new Uint8Array(0)), VoiceSettingsProblem],
        [() => pcmResponse(new Uint8Array([1, 2, 3])), VoiceSettingsProblem],
        [() => new Response(null, { status: 204 }), VoiceSettingsProblem],
        [() => new Response(null, { status: 302, headers: { location: 'https://evil.example/' } }), ApiError],
    ]
    for (const [respond, ErrorType] of badResponses) {
        const host = await signedIn({ [`POST ${base}/live-sample`]: respond })
        await assert.rejects(host.request('sampleLiveVoice', scope), ErrorType)
    }

    // Caller AbortSignal cancels before sending or while in flight.
    const aborted = new AbortController()
    aborted.abort()
    const noSend = await signedIn({})
    await assert.rejects(
        noSend.request('sampleLiveVoice', { ...scope, signal: aborted.signal }),
        (error) => error instanceof Error && error.name === 'AbortError',
    )
    assert.equal(noSend.calls.length, 0)

    const liveCancel = new AbortController()
    let reached
    const arrived = new Promise((resolve) => {
        reached = resolve
    })
    const inFlightCancel = await signedIn({
        [`POST ${base}/live-sample`]: ({ init }) =>
            new Promise((_, reject) => {
                reached()
                init.signal.addEventListener('abort', () => {
                    const err = new Error('aborted')
                    err.name = 'AbortError'
                    reject(err)
                })
            }),
    })
    const pending = inFlightCancel.request('sampleLiveVoice', { ...scope, signal: liveCancel.signal })
    await arrived
    liveCancel.abort()
    await assert.rejects(pending, (error) => error instanceof Error && error.name === 'AbortError')
})

test('avatar keys are never persisted, logged, returned, or reflected in errors, and optional stale checks block overwrites', async () => {
    const store = memoryStore()
    const storedWrites = []
    const trackedStore = {
        get: (key) => store.get(key),
        set: async (key, value) => {
            storedWrites.push({ key, value })
            await store.set(key, value)
        },
        remove: (key) => store.remove(key),
    }

    const { request, calls } = await signedIn(
        {
            [`GET ${base}/simli`]: () => Response.json({ available: true, connected: false }),
            [`PUT ${base}/simli/key`]: () => Response.json({ available: true, connected: true, extra: 'ignored' }),
            [`DELETE ${base}/simli/key`]: () => Response.json({ available: true, connected: false }),
            [`GET ${base}/talking-avatar`]: () => Response.json({ available: true, connected: false }),
            [`PUT ${base}/talking-avatar/key`]: () => Response.json({ available: true, connected: true }),
            [`DELETE ${base}/talking-avatar/key`]: () => Response.json({ available: true, connected: false }),
        },
        { mode: 'device', store: trackedStore },
    )

    const savedSimli = await request('saveSimliKey', {
        ...scope,
        apiKey: `  ${simliKey}  `,
        previous: { available: true, connected: false },
    })
    assert.deepEqual(savedSimli, { available: true, connected: true })
    assert.equal(calls.find((call) => call.route === `PUT ${base}/simli/key`).body.apiKey, simliKey)

    const savedTalking = await request('saveTalkingAvatarKey', {
        ...scope,
        apiKey: talkingKey,
        previous: { available: true, connected: false },
    })
    assert.deepEqual(savedTalking, { available: true, connected: true })

    // Neither key ever entered the secret store or any returned value.
    assert.equal(JSON.stringify(storedWrites).includes(simliKey), false)
    assert.equal(JSON.stringify(storedWrites).includes(talkingKey), false)
    assert.equal(JSON.stringify([savedSimli, savedTalking]).includes(simliKey), false)
    assert.equal(JSON.stringify([savedSimli, savedTalking]).includes(talkingKey), false)

    // Stale avatar state refuses save/delete before sending PUT/DELETE.
    const staleAvatar = await signedIn({
        [`GET ${base}/simli`]: () => Response.json({ available: true, connected: true }),
        [`GET ${base}/talking-avatar`]: () => Response.json({ available: false, connected: false }),
    })
    await assert.rejects(
        staleAvatar.request('saveSimliKey', {
            ...scope,
            apiKey: simliKey,
            previous: { available: true, connected: false },
        }),
        (error) => {
            assert.ok(error instanceof StaleAvatarSettings)
            assert.equal(error.provider, 'simli')
            assert.deepEqual(error.current, { available: true, connected: true })
            assert.equal(`${error.message}${error.stack}`.includes(simliKey), false)
            return true
        },
    )
    await assert.rejects(
        staleAvatar.request('deleteTalkingAvatarKey', {
            ...scope,
            previous: { available: true, connected: true },
        }),
        (error) => error instanceof StaleAvatarSettings && error.provider === 'talkingAvatar',
    )
    assert.deepEqual(
        staleAvatar.calls.map((call) => call.route),
        [`GET ${base}/simli`, `GET ${base}/talking-avatar`],
    )

    // A wire response carrying a secret field fails closed.
    for (const badBody of [
        { available: true, connected: true, apiKey: simliKey },
        { available: true, connected: true, secret: simliKey },
        { available: true, connected: true, token: simliKey },
    ]) {
        const leaky = await signedIn({ [`PUT ${base}/simli/key`]: () => Response.json(badBody) })
        await assert.rejects(leaky.request('saveSimliKey', { ...scope, apiKey: simliKey }), (error) => {
            assert.ok(error instanceof VoiceSettingsProblem)
            assert.equal(`${error.message}${error.stack}${JSON.stringify(error)}`.includes(simliKey), false)
            return true
        })
    }

    // Error messages, refusal fields, or transport errors echoing the key are scrubbed.
    const reflectedCases = [
        ['saveSimliKey', `PUT ${base}/simli/key`, simliKey, () => problem(400, `Rejected suffix ${simliKey.slice(-5)}`), 400],
        ['saveSimliKey', `PUT ${base}/simli/key`, simliKey, () => problem(400, `Rejected key ${simliKey}`), 400],
        [
            'saveSimliKey',
            `PUT ${base}/simli/key`,
            simliKey,
            () => problem(400, 'Invalid key', { refusal: `echo ${simliKey}` }),
            400,
        ],
        [
            'saveTalkingAvatarKey',
            `PUT ${base}/talking-avatar/key`,
            talkingKey,
            () => problem(500, `Proxy echoed ${talkingKey}`),
            500,
        ],
    ]
    for (const [action, route, secret, respond, status] of reflectedCases) {
        const host = await signedIn({ [route]: respond })
        await assert.rejects(host.request(action, { ...scope, apiKey: secret }), (error) => {
            assert.ok(error instanceof ApiError)
            assert.equal(error.status, status)
            assert.equal(error.message, 'The server refused the request.')
            assert.equal(error.refusal, undefined)
            assert.equal(`${error.message}${error.stack}${JSON.stringify(error)}`.includes(secret), false)
            return true
        })
    }

    // Raw transport errors containing the key never reflect it either via createApiTransport or handleVoiceSettings.
    const transportThrow = await signedIn({
        [`PUT ${base}/talking-avatar/key`]: () => {
            throw new Error(`transport saw ${talkingKey}`)
        },
    })
    await assert.rejects(transportThrow.request('saveTalkingAvatarKey', { ...scope, apiKey: talkingKey }), (error) => {
        assert.ok(error instanceof Error)
        assert.equal(`${error.message}${error.stack}${JSON.stringify(error)}`.includes(talkingKey), false)
        return true
    })
    const leakyHttp = {
        spaceId: ids.space,
        async request() {
            throw new Error(`http wrapper echoed ${talkingKey}`)
        },
    }
    const unusedGateway = {
        scope: () => null,
        onReset: () => () => {},
        authorize: async () => null,
        fetch: async () => {
            throw new Error('unused')
        },
    }
    await assert.rejects(
        handleVoiceSettings(leakyHttp, unusedGateway, 'saveTalkingAvatarKey', { apiKey: talkingKey }),
        (error) => {
            assert.ok(error instanceof ApiError)
            assert.equal(error.status, 0)
            assert.equal(error.message, 'The server refused the request.')
            assert.equal(`${error.message}${error.stack}${JSON.stringify(error)}`.includes(talkingKey), false)
            return true
        },
    )
})

test('permissions and server refusals keep their status and plain messages', async () => {
    const cases = [
        ['saveVoiceSettings', 'PUT', '/settings', problem(403, 'Forbidden'), 403, /owners and admins/],
        ['saveVoiceSettings', 'PUT', '/settings', problem(400, 'That model is not available for live in this space.'), 400, /not available for live/],
        ['saveVoiceSettings', 'PUT', '/settings', new Response(null, { status: 404 }), 404, /no longer available/],
        ['simliSettings', 'GET', '/simli', problem(403, 'Forbidden'), 403, /Simli settings/],
        ['saveSimliKey', 'PUT', '/simli/key', problem(403, 'Forbidden'), 403, /Simli settings/],
        ['saveSimliKey', 'PUT', '/simli/key', problem(400, 'Live avatars are disabled on this server.'), 400, /disabled/],
        ['saveSimliKey', 'PUT', '/simli/key', problem(503, 'Service Unavailable'), 503, /cannot store keys/],
        ['deleteSimliKey', 'DELETE', '/simli/key', problem(403, 'Forbidden'), 403, /Simli settings/],
        ['talkingAvatarSettings', 'GET', '/talking-avatar', problem(403, 'Forbidden'), 403, /Talking Avatar settings/],
        ['saveTalkingAvatarKey', 'PUT', '/talking-avatar/key', problem(400, 'Talking Avatar rejected the API key.'), 400, /rejected/],
        ['saveTalkingAvatarKey', 'PUT', '/talking-avatar/key', problem(503, 'Service Unavailable'), 503, /cannot store keys/],
        ['deleteTalkingAvatarKey', 'DELETE', '/talking-avatar/key', new Response(null, { status: 404 }), 404, /no longer available/],
        ['sampleLiveVoice', 'POST', '/live-sample', problem(404, 'That model is not marked for live voice in this space.'), 404, /not marked for live voice/],
        ['sampleLiveVoice', 'POST', '/live-sample', problem(409, 'No model is available for live in this space.'), 409, /No model is available/],
        ['sampleLiveVoice', 'POST', '/live-sample', problem(502, 'The live voice returned no sample audio.'), 502, /no sample audio/],
    ]
    const previous = { listen: null, speak: speakChoice, live: liveChoice }
    for (const [action, method, rest, response, status, match] of cases) {
        const routes = {
            [`GET ${base}/options`]: () => Response.json(wireOptions()),
            [`${method} ${base}${rest}`]: () => response,
        }
        const host = await signedIn(routes, { role: status === 403 ? 'member' : 'admin' })
        await assert.rejects(
            host.request(action, {
                ...scope,
                ...(action === 'saveVoiceSettings' ? { previous, edits: { live: altLiveChoice } } : {}),
                ...(action === 'saveSimliKey' || action === 'saveTalkingAvatarKey' ? { apiKey: simliKey } : {}),
                ...(action === 'sampleLiveVoice' ? { choice: liveChoice } : {}),
            }),
            (error) => error instanceof ApiError && error.status === status && match.test(error.message),
            `${action} (${status})`,
        )
    }
})

test('scope isolation blocks another space or account and drops in-flight work on space switch', async () => {
    const other = { ...scope, space: ids.otherSpace }
    const otherOptions = `GET /api/spaces/${ids.otherSpace}/voice/options`
    const { request, calls } = await signedIn({
        [otherOptions]: () => Response.json(wireOptions()),
    })
    await request('voiceOptions', other)

    const previous = { listen: null, speak: speakChoice, live: liveChoice }
    for (const action of voiceSettingsActions) {
        await assert.rejects(
            request(action, {
                ...scope,
                previous,
                edits: { speak: null },
                apiKey: simliKey,
                choice: liveChoice,
            }),
            /another space/,
            action,
        )
    }
    await assert.rejects(
        request('saveSimliKey', { ...other, account: 'other@example.com', apiKey: simliKey }),
        /another account/,
    )
    // Active space did not switch back to ids.space.
    await request('voiceOptions', other)
    assert.deepEqual(
        calls.map((call) => call.route),
        [otherOptions, otherOptions],
    )

    // Switching space between GET /voice/options and PUT /voice/settings stops the PUT.
    let releaseRead
    const heldRead = new Promise((resolve) => {
        releaseRead = resolve
    })
    let readArrived
    const waitRead = new Promise((resolve) => {
        readArrived = resolve
    })
    const switchDuringSave = await signedIn({
        [`GET ${base}/options`]: async () => {
            readArrived()
            await heldRead
            return Response.json(wireOptions())
        },
        [otherOptions]: () => Response.json(wireOptions()),
    })
    const pendingSave = switchDuringSave.request('saveVoiceSettings', {
        ...scope,
        previous,
        edits: { speak: null },
    })
    const saveRejected = assert.rejects(pendingSave, { message: 'The session changed. Try again.' })
    await waitRead
    await switchDuringSave.request('voiceOptions', other)
    releaseRead()
    await saveRejected
    assert.equal(switchDuringSave.calls.some((call) => call.route.startsWith('PUT')), false)

    // Switching space during an in-flight live sample aborts and rejects.
    let sampleArrived
    const waitSample = new Promise((resolve) => {
        sampleArrived = resolve
    })
    let sampleAborted = false
    const switchDuringSample = await signedIn({
        [`POST ${base}/live-sample`]: ({ init }) =>
            new Promise((_, reject) => {
                sampleArrived()
                init.signal.addEventListener('abort', () => {
                    sampleAborted = true
                    const err = new Error('aborted')
                    err.name = 'AbortError'
                    reject(err)
                })
            }),
        [otherOptions]: () => Response.json(wireOptions()),
    })
    const pendingSample = switchDuringSample.request('sampleLiveVoice', scope)
    const sampleRejected = assert.rejects(pendingSample, { message: 'The session changed. Try again.' })
    await waitSample
    await switchDuringSample.request('voiceOptions', other)
    await sampleRejected
    assert.equal(sampleAborted, true)
})

test('ambiguous write and sample failures are never retried', async () => {
    const previous = { listen: null, speak: speakChoice, live: liveChoice }
    const writeActions = [
        ['saveVoiceSettings', `PUT ${base}/settings`, { previous, edits: { speak: null } }],
        ['saveSimliKey', `PUT ${base}/simli/key`, { apiKey: simliKey }],
        ['deleteSimliKey', `DELETE ${base}/simli/key`, {}],
        ['saveTalkingAvatarKey', `PUT ${base}/talking-avatar/key`, { apiKey: talkingKey }],
        ['deleteTalkingAvatarKey', `DELETE ${base}/talking-avatar/key`, {}],
        ['sampleLiveVoice', `POST ${base}/live-sample`, { choice: liveChoice }],
    ]
    const ambiguousFailures = [
        ['500', () => problem(500, 'Internal error')],
        ['502', () => problem(502, 'Bad gateway')],
        ['503', () => problem(503, 'Unavailable')],
        ['504', () => problem(504, 'Gateway timeout')],
        ['401', () => problem(401, 'Sign in again.')],
        [
            'network drop',
            () => {
                throw new TypeError('connection reset')
            },
        ],
    ]

    for (const [action, route, args] of writeActions) {
        for (const [label, fail] of ambiguousFailures) {
            let attempts = 0
            const host = await signedIn(
                {
                    [`GET ${base}/options`]: () => Response.json(wireOptions()),
                    [route]: () => {
                        attempts += 1
                        return fail()
                    },
                },
                { mode: 'device' },
            )
            await assert.rejects(host.request(action, { ...scope, ...args }), Error, `${action} on ${label}`)
            assert.equal(attempts, 1, `${action} must never retry after ${label}`)
        }
    }

    // Timeout on a write or sample fails once and never retries.
    for (const [action, route, args] of [
        ['saveSimliKey', `PUT ${base}/simli/key`, { apiKey: simliKey }],
        ['sampleLiveVoice', `POST ${base}/live-sample`, {}],
    ]) {
        let attempts = 0
        const host = await signedIn(
            {
                [route]: ({ init }) =>
                    new Promise((_, reject) => {
                        attempts += 1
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
            host.request(action, { ...scope, ...args }),
            (error) => error instanceof ApiError && error.status === 0 && /ran out of time/.test(error.message),
        )
        assert.equal(attempts, 1, `${action} must never retry after timeout`)
    }
    assert.equal(voiceSettingsWrites.length, 5)
})

test('invalid arguments send nothing and unreadable server answers fail closed', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            return { status: 200, value: { available: 'yes' } }
        },
    }
    const gateway = {
        scope: () => ({
            origin: 'https://example.com',
            userId: 'owner',
            email: 'owner@example.com',
            spaceId: ids.space,
            generation: 1,
        }),
        onReset: () => () => {},
        authorize: async () => {
            calls.push('authorize')
            return null
        },
        fetch: async () => {
            calls.push('fetch')
            throw new Error('should not fetch')
        },
    }

    const previous = { listen: null, speak: speakChoice, live: liveChoice }
    const badEdits = [
        undefined,
        null,
        {},
        { cellular: liveChoice },
        { speak: undefined },
        { speak: { connectionId: null, model: 'server-tts', voice: null } },
        { speak: { connectionId: '00000000-0000-0000-0000-000000000000', model: 'tts-1' } },
        { speak: { connectionId: 'not-a-uuid', model: 'tts-1' } },
        { speak: { connectionId: ids.speechConnection, model: '  ' } },
        { speak: { connectionId: ids.speechConnection, model: 'm'.repeat(201) } },
        { speak: { connectionId: ids.speechConnection, model: 'tts-1', voice: 'bad\nvoice' } },
        { speak: { connectionId: ids.speechConnection, model: 'tts-1', voice: 'v'.repeat(201) } },
        { speak: { connectionId: ids.speechConnection, model: 'tts-1', voice: '\ud800' } },
    ]
    for (const edits of badEdits) {
        await assert.rejects(
            handleVoiceSettings(http, gateway, 'saveVoiceSettings', { previous, edits }),
            VoiceSettingsProblem,
        )
    }
    await assert.rejects(
        handleVoiceSettings(http, gateway, 'saveVoiceSettings', { edits: { speak: null } }),
        /Load the voice settings/,
    )
    await assert.rejects(
        handleVoiceSettings(http, gateway, 'saveVoiceSettings', { previous: { listen: null }, edits: { speak: null } }),
        VoiceSettingsProblem,
    )

    // Bad live sample args.
    for (const args of [
        { connectionId: ids.liveConnection, model: 'gemini-live' },
        { voice: 'Kore' },
        { choice: { connectionId: ids.liveConnection, model: '' } },
        { choice: { model: 'gemini-live' } },
        { signal: 'not-a-signal' },
    ]) {
        await assert.rejects(handleVoiceSettings(http, gateway, 'sampleLiveVoice', args), VoiceSettingsProblem)
    }

    // Bad avatar API keys fail closed without reflecting the input.
    const badKeys = [
        undefined,
        null,
        123,
        '',
        '   ',
        'bad key with space',
        'bad\nkey',
        'bad\tkey',
        'non-ascii-é',
        'k'.repeat(avatarKeyMaxLength + 1),
    ]
    for (const apiKey of badKeys) {
        for (const action of ['saveSimliKey', 'saveTalkingAvatarKey']) {
            await assert.rejects(handleVoiceSettings(http, gateway, action, { apiKey }), (error) => {
                assert.ok(error instanceof VoiceSettingsProblem)
                if (typeof apiKey === 'string' && apiKey.trim()) {
                    assert.equal(error.message.includes(apiKey.trim()), false)
                }
                return true
            })
        }
    }

    // Malformed optional previous on avatar writes fails closed before network.
    await assert.rejects(
        handleVoiceSettings(http, gateway, 'saveSimliKey', { apiKey: simliKey, previous: { available: 'yes' } }),
        VoiceSettingsProblem,
    )
    await assert.rejects(
        handleVoiceSettings(http, gateway, 'deleteTalkingAvatarKey', { previous: { available: true } }),
        VoiceSettingsProblem,
    )
    await assert.rejects(handleVoiceSettings(http, gateway, 'unknownAction'), /no HTTP mapping/)
    assert.deepEqual(calls, [])

    // Unreadable server payloads fail closed.
    for (const action of [
        'simliSettings',
        'saveSimliKey',
        'deleteSimliKey',
        'talkingAvatarSettings',
        'saveTalkingAvatarKey',
        'deleteTalkingAvatarKey',
    ]) {
        await assert.rejects(
            handleVoiceSettings(http, gateway, action, { apiKey: simliKey }),
            VoiceSettingsProblem,
        )
    }
    await assert.rejects(
        handleVoiceSettings(http, gateway, 'saveVoiceSettings', { previous, edits: { speak: null } }),
        VoiceSettingsProblem,
    )
})
