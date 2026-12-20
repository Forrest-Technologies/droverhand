import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import { PhoneConnectionProblem, phoneKeyMaxLength } from '../src/phoneConnections.ts'
import {
    handlePhoneConnections,
    phoneConnectionActions,
    phoneConnectionWrites,
} from '../src/phoneConnectionHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    liveConnection: '22222222-2222-4222-8222-222222222222',
    compatConnection: '33333333-3333-4333-8333-333333333333',
}

const phoneBase = `/api/spaces/${ids.space}/phone-connections`
const blandBase = `${phoneBase}/bland`
const cellularPath = `/api/spaces/${ids.space}/voice/cellular`
const scope = { account: 'owner@example.com', space: ids.space }
const apiKey = `org_test_${crypto.randomUUID().replaceAll('-', '')}`
const replacementKey = `org_next_${crypto.randomUUID().replaceAll('-', '')}`

function wireKind(extras = {}) {
    return {
        kind: 'bland',
        displayName: 'Bland',
        keyHint: 'Made in your Bland account, under API keys.',
        capabilities: ['calls'],
        tools: ['Place a phone call', 'Check a phone call', 'Read a call transcript'],
        extraMetadata: 'ignored',
        ...extras,
    }
}

function wireConnection(extras = {}) {
    return {
        kind: 'bland',
        displayName: 'Bland',
        hasKey: true,
        status: 'ready',
        testedAt: '2026-12-20T00:15:00Z',
        lastError: null,
        capabilities: ['calls'],
        tools: ['Place a phone call', 'Check a phone call', 'Read a call transcript'],
        extraField: 'ignored',
        ...extras,
    }
}

const projectedKind = {
    kind: 'bland',
    displayName: 'Bland',
    keyHint: 'Made in your Bland account, under API keys.',
    capabilities: ['calls'],
    tools: ['Place a phone call', 'Check a phone call', 'Read a call transcript'],
}

const projectedReadyConnection = {
    kind: 'bland',
    displayName: 'Bland',
    hasKey: true,
    status: 'ready',
    testedAt: '2026-12-20T00:15:00Z',
    lastError: null,
    capabilities: ['calls'],
    tools: ['Place a phone call', 'Check a phone call', 'Read a call transcript'],
}

function wireVoiceOptions(cellularSelected = null, extras = {}) {
    return {
        listen: { sources: [], selected: null },
        speak: { sources: [], selected: null },
        live: {
            sources: [
                {
                    connectionId: ids.liveConnection,
                    connectionName: 'Gemini Live',
                    model: 'gemini-2.5-flash-live',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
            ],
            selected: {
                connectionId: ids.liveConnection,
                connectionName: 'Gemini Live',
                model: 'gemini-2.5-flash-live',
                voice: 'Kore',
                isServer: false,
                isPrivateAddress: false,
                automatic: true,
            },
        },
        cellular: {
            sources: [
                {
                    connectionId: ids.liveConnection,
                    connectionName: 'Gemini Live',
                    model: 'gemini-2.5-flash-live',
                    isServer: false,
                    isPrivateAddress: false,
                    allowCustomVoice: false,
                },
                {
                    connectionId: ids.compatConnection,
                    connectionName: 'Local Realtime',
                    model: 'custom-live-1',
                    isServer: false,
                    isPrivateAddress: true,
                    allowCustomVoice: true,
                },
            ],
            selected: cellularSelected,
        },
        limits: {
            maxRecordingBytes: 26214400,
            maxReadAloudCharacters: 4000,
            maxCallMinutes: 10,
        },
        ...extras,
    }
}

function problem(status, title, extras = {}) {
    return Response.json(
        { status, title, ...extras },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

async function signedIn(routes, { role = 'admin', mode = 'browser', store, timeoutMs } = {}) {
    const calls = []
    const request = createApiTransport({
        mode,
        store: store ?? (mode === 'device' ? memoryStore() : undefined),
        timeoutMs,
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role },
                    ],
                })
            }
            if (path === '/api/native/session') {
                return Response.json({
                    accessToken: 'native-access',
                    refreshToken: 'native-refresh',
                    expiresIn: 600,
                })
            }
            if (path === '/api/sign-out') return new Response(null, { status: 204 })
            const route = `${init.method} ${path}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond({ url, init })
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('all six tools.phone actions are registered and match OpenAPI v1 routes', () => {
    const openApi = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const expectedOps = new Set([
        'GetPhoneConnections',
        'ConnectPhoneConnection',
        'DisconnectPhoneConnection',
        'ReplacePhoneConnectionKey',
        'TestPhoneConnection',
        'SaveCellularVoice',
    ])
    const contractRoutes = Object.entries(openApi.paths)
        .flatMap(([path, methods]) =>
            Object.entries(methods)
                .filter(([, op]) => op && typeof op === 'object' && expectedOps.has(op.operationId))
                .map(([method]) => `${method.toUpperCase()} ${path.replace('{spaceId}', ids.space).replace('{kind}', 'bland')}`),
        )
        .sort()
    assert.deepEqual(
        contractRoutes,
        [
            `DELETE ${blandBase}`,
            `GET ${phoneBase}`,
            `POST ${phoneBase}`,
            `POST ${blandBase}/key`,
            `POST ${blandBase}/test`,
            `PUT ${cellularPath}`,
        ].sort(),
    )
    assert.equal(phoneConnectionActions.length, 6)
    assert.equal(phoneConnectionWrites.length, 5)
    assert.equal(new Set(phoneConnectionActions).size, 6)
    for (const action of phoneConnectionActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }
})

test('phoneConnections projects connections, kinds, and phoneCallsAllowed and strips extra fields', async () => {
    const { request, calls } = await signedIn(
        {
            [`GET ${phoneBase}`]: () =>
                Response.json({
                    connections: [wireConnection()],
                    kinds: [wireKind()],
                    phoneCallsAllowed: true,
                    harmlessExtra: 'ignored',
                }),
        },
        { role: 'member' },
    )
    const view = await request('phoneConnections', scope)
    assert.deepEqual(view, {
        connections: [projectedReadyConnection],
        kinds: [projectedKind],
        phoneCallsAllowed: true,
    })
    assert.deepEqual(calls, [{ route: `GET ${phoneBase}`, body: undefined }])
    assert.equal(JSON.stringify(view).includes('ignored'), false)

    const disabled = await signedIn({
        [`GET ${phoneBase}`]: () =>
            Response.json({
                connections: [],
                kinds: [wireKind()],
                phoneCallsAllowed: false,
            }),
    })
    assert.deepEqual(await disabled.request('phoneConnections', scope), {
        connections: [],
        kinds: [projectedKind],
        phoneCallsAllowed: false,
    })
})

test('connect, replace key, test outcomes, and disconnect follow Python routes and v1 contracts', async () => {
    const pendingConnection = {
        kind: 'bland',
        displayName: 'Bland',
        hasKey: true,
        status: 'pending',
        testedAt: null,
        lastError: null,
        capabilities: ['calls'],
        tools: [],
    }
    let testIndex = 0
    const testOutcomes = [
        {
            succeeded: true,
            failure: null,
            message: 'Connected to Bland.',
            connection: wireConnection(),
        },
        {
            succeeded: false,
            failure: 'retry_later',
            message: 'Bland is limiting requests.',
            connection: wireConnection({ status: 'ready', testedAt: '2026-12-20T00:16:00Z' }),
        },
        {
            succeeded: false,
            failure: 'invalid_key',
            message: 'Bland refused that key.',
            connection: wireConnection({
                status: 'failed',
                testedAt: '2026-12-20T00:17:00Z',
                lastError: 'Bland refused that key.',
                tools: [],
            }),
        },
        {
            succeeded: false,
            failure: 'unreachable',
            message: 'Bland could not be reached.',
            connection: wireConnection({
                status: 'failed',
                testedAt: '2026-12-20T00:18:00Z',
                lastError: 'Bland could not be reached.',
                tools: [],
            }),
        },
        {
            succeeded: false,
            failure: 'rejected',
            message: 'This server has no adapter for that kind of phone connection.',
            connection: wireConnection({
                status: 'pending',
                testedAt: null,
                lastError: null,
                tools: [],
            }),
        },
    ]

    const { request, calls } = await signedIn({
        [`POST ${phoneBase}`]: () => Response.json(pendingConnection),
        [`POST ${blandBase}/key`]: () => Response.json(pendingConnection),
        [`POST ${blandBase}/test`]: () => Response.json(testOutcomes[testIndex++]),
        [`DELETE ${blandBase}`]: () => new Response(null, { status: 204 }),
    })

    const connected = await request('connectPhoneConnection', {
        ...scope,
        kind: ' bland ',
        apiKey: `  ${apiKey}\n`,
    })
    assert.deepEqual(connected, pendingConnection)

    const replaced = await request('replacePhoneConnectionKey', {
        ...scope,
        kind: 'bland',
        apiKey: ` ${replacementKey} `,
    })
    assert.deepEqual(replaced, pendingConnection)

    const readyTest = await request('testPhoneConnection', { ...scope, kind: 'bland' })
    assert.deepEqual(readyTest, {
        succeeded: true,
        failure: null,
        message: 'Connected to Bland.',
        connection: projectedReadyConnection,
    })

    const retryLater = await request('testPhoneConnection', { ...scope, kind: 'bland' })
    assert.equal(retryLater.succeeded, false)
    assert.equal(retryLater.failure, 'retry_later')
    assert.equal(retryLater.connection.status, 'ready')

    const invalidKey = await request('testPhoneConnection', { ...scope, kind: 'bland' })
    assert.equal(invalidKey.succeeded, false)
    assert.equal(invalidKey.failure, 'invalid_key')
    assert.equal(invalidKey.connection.status, 'failed')
    assert.equal(invalidKey.connection.lastError, 'Bland refused that key.')
    assert.deepEqual(invalidKey.connection.tools, [])

    const unreachable = await request('testPhoneConnection', { ...scope, kind: 'bland' })
    assert.equal(unreachable.failure, 'unreachable')

    const rejected = await request('testPhoneConnection', { ...scope, kind: 'bland' })
    assert.equal(rejected.failure, 'rejected')

    const removed = await request('disconnectPhoneConnection', { ...scope, kind: 'bland' })
    assert.equal(removed, undefined)

    assert.deepEqual(calls, [
        { route: `POST ${phoneBase}`, body: { kind: 'bland', apiKey } },
        { route: `POST ${blandBase}/key`, body: { apiKey: replacementKey } },
        { route: `POST ${blandBase}/test`, body: undefined },
        { route: `POST ${blandBase}/test`, body: undefined },
        { route: `POST ${blandBase}/test`, body: undefined },
        { route: `POST ${blandBase}/test`, body: undefined },
        { route: `POST ${blandBase}/test`, body: undefined },
        { route: `DELETE ${blandBase}`, body: undefined },
    ])
})

test('saveCellularVoice saves an explicit choice, supports custom voices, and restores automatic with null', async () => {
    let step = 0
    const { request, calls } = await signedIn({
        [`PUT ${cellularPath}`]: () => {
            step += 1
            if (step === 1) {
                return Response.json(
                    wireVoiceOptions({
                        connectionId: ids.liveConnection,
                        connectionName: 'Gemini Live',
                        model: 'gemini-2.5-flash-live',
                        voice: 'Puck',
                        isServer: false,
                        isPrivateAddress: false,
                        automatic: false,
                    }),
                )
            }
            if (step === 2) {
                return Response.json(
                    wireVoiceOptions({
                        connectionId: ids.compatConnection,
                        connectionName: 'Local Realtime',
                        model: 'custom-live-1',
                        voice: 'custom_voice_id',
                        isServer: false,
                        isPrivateAddress: true,
                        automatic: false,
                    }),
                )
            }
            return Response.json(wireVoiceOptions(null))
        },
    })

    const explicit = await request('saveCellularVoice', {
        ...scope,
        choice: {
            connectionId: ids.liveConnection.toUpperCase(),
            model: ' gemini-2.5-flash-live ',
            voice: ' Puck ',
        },
    })
    assert.equal(explicit.cellular?.selected?.connectionId, ids.liveConnection)
    assert.equal(explicit.cellular?.selected?.voice, 'Puck')
    assert.equal(explicit.cellular?.selected?.automatic, false)
    assert.equal(explicit.cellular?.sources[1]?.allowCustomVoice, true)

    const customVoice = await request('saveCellularVoice', {
        ...scope,
        choice: {
            connectionId: ids.compatConnection,
            model: 'custom-live-1',
            voice: 'custom_voice_id',
        },
    })
    assert.equal(customVoice.cellular?.selected?.voice, 'custom_voice_id')
    assert.equal(customVoice.cellular?.selected?.isPrivateAddress, true)

    const automatic = await request('saveCellularVoice', { ...scope, choice: null })
    assert.equal(automatic.cellular?.selected, undefined)
    assert.equal(automatic.live.selected?.voice, 'Kore')

    assert.deepEqual(calls, [
        {
            route: `PUT ${cellularPath}`,
            body: {
                choice: {
                    connectionId: ids.liveConnection,
                    model: 'gemini-2.5-flash-live',
                    voice: 'Puck',
                },
            },
        },
        {
            route: `PUT ${cellularPath}`,
            body: {
                choice: {
                    connectionId: ids.compatConnection,
                    model: 'custom-live-1',
                    voice: 'custom_voice_id',
                },
            },
        },
        {
            route: `PUT ${cellularPath}`,
            body: { choice: null },
        },
    ])
})

test('phone API keys are never persisted, logged, returned, or echoed in any error', async () => {
    const storeWrites = []
    const storeMap = new Map()
    const spyStore = {
        get: async (key) => storeMap.get(key) ?? null,
        set: async (key, value) => {
            storeWrites.push({ key, value })
            storeMap.set(key, value)
        },
        remove: async (key) => {
            storeMap.delete(key)
        },
    }
    const logged = []
    const origLog = console.log
    const origWarn = console.warn
    const origError = console.error
    const origDebug = console.debug
    const capture = (...args) => logged.push(args.map(String).join(' '))
    console.log = capture
    console.warn = capture
    console.error = capture
    console.debug = capture
    try {
        const { request } = await signedIn(
            {
                [`POST ${phoneBase}`]: () =>
                    Response.json(
                        wireConnection({ status: 'pending', testedAt: null, lastError: null, tools: [] }),
                    ),
                [`POST ${blandBase}/key`]: () =>
                    Response.json(
                        wireConnection({ status: 'pending', testedAt: null, lastError: null, tools: [] }),
                    ),
            },
            { mode: 'device', store: spyStore },
        )

        const connected = await request('connectPhoneConnection', { ...scope, kind: 'bland', apiKey })
        const replaced = await request('replacePhoneConnectionKey', {
            ...scope,
            kind: 'bland',
            apiKey: replacementKey,
        })
        assert.equal(JSON.stringify([connected, replaced]).includes(apiKey), false)
        assert.equal(JSON.stringify([connected, replaced]).includes(replacementKey), false)
        assert.equal(JSON.stringify(storeWrites).includes(apiKey), false)
        assert.equal(JSON.stringify(storeWrites).includes(replacementKey), false)
        assert.equal(logged.length, 0)
    } finally {
        console.log = origLog
        console.warn = origWarn
        console.error = origError
        console.debug = origDebug
    }

    // Fixed errors on key writes scrub full keys, fragments, refusal/conflict metadata, and arbitrary provider text.
    const reflectedCases = [
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(400, `Rejected suffix ${apiKey.slice(-6)}`), 400, 'The server refused the request.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(400, `Bad key ${apiKey}`), 400, 'The server refused the request.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(400, `Echo ${encodeURIComponent(apiKey)}`), 400, 'The server refused the request.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(400, 'Invalid', { refusal: `echo ${apiKey}` }), 400, 'The server refused the request.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => Response.json({ echoed: apiKey }, { status: 409 }), 409, 'That phone provider is already connected in this space.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(400, 'The operator of this server has not allowed phone calls.'), 400, 'The operator of this server has not allowed phone calls.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(400, 'Paste the key without spaces or line breaks.'), 400, 'Paste the key without spaces or line breaks.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(401, `Token ${apiKey}`), 401, 'Sign in before continuing.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(403, `Denied ${apiKey}`), 403, 'Only owners and admins of this space can manage phone connections.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(404, `Missing ${apiKey}`), 404, 'That space is no longer available.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(503, `Vault error ${apiKey}`), 503, 'The server cannot store phone keys right now.'],
        ['connectPhoneConnection', `POST ${phoneBase}`, apiKey, () => problem(500, `Proxy echoed ${apiKey}`), 500, 'The server refused the request.'],
        ['replacePhoneConnectionKey', `POST ${blandBase}/key`, replacementKey, () => problem(400, `Rejected prefix ${replacementKey.slice(0, 8)}`), 400, 'The server refused the request.'],
        ['replacePhoneConnectionKey', `POST ${blandBase}/key`, replacementKey, () => problem(404, `Missing ${replacementKey}`), 404, 'That phone connection or space is no longer available.'],
        ['replacePhoneConnectionKey', `POST ${blandBase}/key`, replacementKey, () => problem(409, `Conflict ${replacementKey}`), 409, 'That phone connection changed while updating the key. Reload and try again.'],
        ['replacePhoneConnectionKey', `POST ${blandBase}/key`, replacementKey, () => problem(503, `Vault down ${replacementKey}`), 503, 'The server cannot store phone keys right now.'],
        ['replacePhoneConnectionKey', `POST ${blandBase}/key`, replacementKey, () => problem(400, 'The operator of this server has not allowed phone calls.'), 400, 'The operator of this server has not allowed phone calls.'],
    ]

    for (const [action, route, secret, respond, status, expectedMessage] of reflectedCases) {
        const host = await signedIn({ [route]: respond })
        await assert.rejects(
            host.request(action, { ...scope, kind: 'bland', apiKey: secret }),
            (error) => {
                assert.equal(error instanceof ApiError, true, `${action} ${status}`)
                assert.equal(error.status, status, `${action} ${status}`)
                assert.equal(error.message, expectedMessage, `${action} ${status}`)
                assert.equal(error.refusal, undefined, `${action} ${status}`)
                assert.equal(error.conflict, undefined, `${action} ${status}`)
                const serialized = `${error.message}\n${error.stack ?? ''}\n${JSON.stringify(error)}`
                assert.equal(serialized.includes(secret), false, `${action} ${status}`)
                assert.equal(serialized.includes(secret.slice(-6)), false, `${action} ${status}`)
                assert.equal(serialized.includes(secret.slice(0, 8)), false, `${action} ${status}`)
                return true
            },
        )
    }

    // Raw transport wrapper errors echoing a key never leak through handlePhoneConnections either.
    const leakyHttp = {
        spaceId: ids.space,
        async request() {
            throw new Error(`http wrapper echoed ${replacementKey}`)
        },
    }
    await assert.rejects(
        handlePhoneConnections(leakyHttp, 'replacePhoneConnectionKey', { kind: 'bland', apiKey: replacementKey }),
        (error) => {
            assert.equal(error instanceof ApiError, true)
            assert.equal(error.status, 0)
            assert.equal(error.message, 'The server refused the request.')
            assert.equal(`${error.message}\n${error.stack ?? ''}`.includes(replacementKey), false)
            return true
        },
    )
})

test('non-key refusals keep HTTP status, specific domain messages, and friendly 403/404 fallbacks', async () => {
    const cases = [
        ['phoneConnections', 'GET', phoneBase, problem(403, 'Forbidden'), 403, /cannot view phone connections/],
        ['phoneConnections', 'GET', phoneBase, new Response(null, { status: 404 }), 404, /That space is no longer available/],
        ['disconnectPhoneConnection', 'DELETE', blandBase, problem(403, 'Forbidden'), 403, /owners and admins/],
        ['disconnectPhoneConnection', 'DELETE', blandBase, new Response(null, { status: 404 }), 404, /phone connection or space/],
        ['disconnectPhoneConnection', 'DELETE', blandBase, problem(400, 'The operator of this server has not allowed phone calls.'), 400, /not allowed phone calls/],
        ['testPhoneConnection', 'POST', `${blandBase}/test`, problem(403, 'Forbidden'), 403, /owners and admins/],
        ['testPhoneConnection', 'POST', `${blandBase}/test`, new Response(null, { status: 404 }), 404, /phone connection or space/],
        ['testPhoneConnection', 'POST', `${blandBase}/test`, problem(400, 'The operator of this server has not allowed phone calls.'), 400, /not allowed phone calls/],
        ['saveCellularVoice', 'PUT', cellularPath, problem(403, 'Forbidden'), 403, /cellular voice settings/],
        ['saveCellularVoice', 'PUT', cellularPath, new Response(null, { status: 404 }), 404, /That space is no longer available/],
        ['saveCellularVoice', 'PUT', cellularPath, problem(400, 'Choose a connected Live model and a voice it supports.'), 400, /connected Live model/],
    ]

    for (const [action, method, path, response, status, match] of cases) {
        const { request } = await signedIn({ [`${method} ${path}`]: () => response })
        await assert.rejects(
            request(action, {
                ...scope,
                kind: 'bland',
                choice: { connectionId: ids.liveConnection, model: 'gemini-2.5-flash-live', voice: 'Kore' },
            }),
            (error) => error instanceof ApiError && error.status === status && match.test(error.message),
            `${action} (${status})`,
        )
    }
})

test('scope enforcement blocks stale spaces, wrong accounts, and mid-flight space switch or sign-out', async () => {
    const other = { ...scope, space: ids.otherSpace }
    const otherBots = `GET /api/spaces/${ids.otherSpace}/bots`
    const { request, calls } = await signedIn({
        [otherBots]: () => Response.json([]),
    })
    await request('bots', other)

    for (const action of phoneConnectionActions) {
        await assert.rejects(
            request(action, {
                ...scope,
                kind: 'bland',
                apiKey,
                choice: null,
            }),
            /another space/,
            action,
        )
    }
    await assert.rejects(
        request('connectPhoneConnection', {
            ...other,
            account: 'other@example.com',
            kind: 'bland',
            apiKey,
        }),
        /another account/,
    )
    await assert.rejects(request('phoneConnections', { space: ids.otherSpace }), /account and a space/)
    await request('bots', other)
    assert.deepEqual(
        calls.map((call) => call.route),
        [otherBots, otherBots],
    )

    // Mid-flight space switch and logout reject stale answers across key writes, tests, and cellular voice.
    const inFlightCases = [
        ['connectPhoneConnection', `POST ${phoneBase}`, { kind: 'bland', apiKey }, () => Response.json(wireConnection())],
        ['testPhoneConnection', `POST ${blandBase}/test`, { kind: 'bland' }, () => Response.json({ succeeded: true, failure: null, message: 'OK', connection: wireConnection() })],
        ['saveCellularVoice', `PUT ${cellularPath}`, { choice: null }, () => Response.json(wireVoiceOptions(null))],
    ]
    for (const [action, route, extraArgs, answer] of inFlightCases) {
        for (const switchKind of ['space', 'logout']) {
            let release
            const held = new Promise((resolve) => {
                release = resolve
            })
            let reached
            const arrived = new Promise((resolve) => {
                reached = resolve
            })
            const host = await signedIn({
                [route]: async () => {
                    reached()
                    await held
                    return answer()
                },
                [otherBots]: () => Response.json([]),
            })
            const pending = host.request(action, { ...scope, ...extraArgs })
            const rejected = assert.rejects(pending, { message: 'The session changed. Try again.' })
            await arrived
            if (switchKind === 'space') {
                await host.request('bots', other)
            } else {
                await host.request('logout')
            }
            release()
            await rejected
        }
    }
})

test('no phone action performs automatic retries on 5xx, 401, 429, network error, or timeout', async () => {
    const scenarios = [
        ['phoneConnections', `GET ${phoneBase}`, {}],
        ['connectPhoneConnection', `POST ${phoneBase}`, { kind: 'bland', apiKey }],
        ['disconnectPhoneConnection', `DELETE ${blandBase}`, { kind: 'bland' }],
        ['replacePhoneConnectionKey', `POST ${blandBase}/key`, { kind: 'bland', apiKey: replacementKey }],
        ['testPhoneConnection', `POST ${blandBase}/test`, { kind: 'bland' }],
        ['saveCellularVoice', `PUT ${cellularPath}`, { choice: null }],
    ]
    const failures = [
        ['500', () => problem(500, 'Internal error')],
        ['502', () => problem(502, 'Bad gateway')],
        ['503', () => problem(503, 'Service unavailable')],
        ['504', () => problem(504, 'Gateway timeout')],
        ['401', () => problem(401, 'Sign in again.')],
        ['429', () => problem(429, 'Too many requests')],
        [
            'network drop',
            () => {
                throw new TypeError(`Network error sending ${apiKey}`)
            },
        ],
    ]

    for (const [action, route, extraArgs] of scenarios) {
        for (const [label, fail] of failures) {
            let attempts = 0
            const host = await signedIn(
                {
                    [route]: () => {
                        attempts += 1
                        return fail()
                    },
                },
                { mode: 'device' },
            )
            await assert.rejects(
                host.request(action, { ...scope, ...extraArgs }),
                (error) => {
                    assert.equal(error instanceof Error, true)
                    const serialized = `${error.message}\n${error.stack ?? ''}`
                    assert.equal(serialized.includes(apiKey), false)
                    assert.equal(serialized.includes(replacementKey), false)
                    return true
                },
                `${action} on ${label}`,
            )
            assert.equal(attempts, 1, `${action} must not retry on ${label}`)
        }
    }

    // Timeout on key write and connection test fails once and never retries.
    for (const [action, route, extraArgs] of [
        ['connectPhoneConnection', `POST ${phoneBase}`, { kind: 'bland', apiKey }],
        ['testPhoneConnection', `POST ${blandBase}/test`, { kind: 'bland' }],
        ['saveCellularVoice', `PUT ${cellularPath}`, { choice: null }],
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
            host.request(action, { ...scope, ...extraArgs }),
            (error) => error instanceof ApiError && error.status === 0 && /ran out of time/.test(error.message),
            `${action} timeout`,
        )
        assert.equal(attempts, 1, `${action} must not retry after timeout`)
    }
})

test('client-side validation fails closed before any HTTP call and never echoes keys', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            return { status: 200, value: {} }
        },
    }

    const badKinds = [undefined, null, 123, '', '   ', 'bland/extra', 'bland\\x', 'a?b', 'a#b', 'a%20b', '.', '..', 'bad kind', 'bad\nkind', 'k'.repeat(65), '\ud800']
    for (const kind of badKinds) {
        await assert.rejects(handlePhoneConnections(http, 'connectPhoneConnection', { kind, apiKey }), PhoneConnectionProblem)
        await assert.rejects(handlePhoneConnections(http, 'disconnectPhoneConnection', { kind }), PhoneConnectionProblem)
        await assert.rejects(handlePhoneConnections(http, 'replacePhoneConnectionKey', { kind, apiKey }), PhoneConnectionProblem)
        await assert.rejects(handlePhoneConnections(http, 'testPhoneConnection', { kind }), PhoneConnectionProblem)
    }

    const badKeys = [
        undefined,
        null,
        123,
        '',
        '   ',
        `org_${crypto.randomUUID()} space`,
        `org_${crypto.randomUUID()}\nline`,
        `org_${crypto.randomUUID()}\ttab`,
        `org_${crypto.randomUUID()}\u0000null`,
        'k'.repeat(phoneKeyMaxLength + 1),
        'bad\ud800key',
    ]
    for (const badKey of badKeys) {
        for (const action of ['connectPhoneConnection', 'replacePhoneConnectionKey']) {
            await assert.rejects(
                handlePhoneConnections(http, action, { kind: 'bland', apiKey: badKey }),
                (error) => {
                    assert.equal(error instanceof PhoneConnectionProblem, true, action)
                    if (typeof badKey === 'string' && badKey.trim()) {
                        assert.equal(error.message.includes(badKey.trim()), false, action)
                    }
                    return true
                },
            )
        }
    }

    const badCellularArgs = [
        {},
        { choice: undefined },
        { connectionId: ids.liveConnection, model: 'gemini-2.5-flash-live' },
        { voice: 'Kore' },
        { choice: 'automatic' },
        { choice: [] },
        { choice: { connectionId: null, model: 'gemini-2.5-flash-live' } },
        { choice: { connectionId: '00000000-0000-0000-0000-000000000000', model: 'gemini-2.5-flash-live' } },
        { choice: { connectionId: 'not-a-uuid', model: 'gemini-2.5-flash-live' } },
        { choice: { connectionId: ids.liveConnection, model: '   ' } },
        { choice: { connectionId: ids.liveConnection, model: null } },
        { choice: { connectionId: ids.liveConnection, model: 'm'.repeat(201) } },
        { choice: { connectionId: ids.liveConnection, model: 'bad\nmodel' } },
        { choice: { connectionId: ids.liveConnection, model: 'gemini-2.5-flash-live', voice: 42 } },
        { choice: { connectionId: ids.liveConnection, model: 'gemini-2.5-flash-live', voice: 'bad\nvoice' } },
        { choice: { connectionId: ids.liveConnection, model: 'gemini-2.5-flash-live', voice: 'v'.repeat(201) } },
        { choice: { connectionId: ids.liveConnection, model: 'gemini-2.5-flash-live', voice: '\ud800' } },
    ]
    for (const args of badCellularArgs) {
        await assert.rejects(handlePhoneConnections(http, 'saveCellularVoice', args), PhoneConnectionProblem)
    }

    await assert.rejects(handlePhoneConnections(http, 'unknownPhoneAction', {}), /no HTTP mapping/)
    assert.deepEqual(calls, [])
})

test('unreadable responses and responses carrying secret fields fail closed', async () => {
    const cases = [
        ['phoneConnections', {}, { connections: [], kinds: [], phoneCallsAllowed: 'yes' }],
        ['phoneConnections', {}, { connections: [wireConnection({ status: 'connected' })], kinds: [], phoneCallsAllowed: true }],
        ['phoneConnections', {}, { connections: [wireConnection({ apiKey })], kinds: [], phoneCallsAllowed: true }],
        ['phoneConnections', {}, { connections: [wireConnection({ keySecretId: 'secret-id' })], kinds: [], phoneCallsAllowed: true }],
        ['phoneConnections', {}, { connections: [], kinds: [wireKind({ apiKey })], phoneCallsAllowed: true }],
        ['phoneConnections', {}, { connections: [], kinds: [], phoneCallsAllowed: true, token: apiKey }],
        ['connectPhoneConnection', { kind: 'bland', apiKey }, wireConnection({ apiKey })],
        ['connectPhoneConnection', { kind: 'bland', apiKey }, wireConnection({ hasKey: 'yes' })],
        ['connectPhoneConnection', { kind: 'bland', apiKey }, wireConnection({ testedAt: 123 })],
        ['connectPhoneConnection', { kind: 'bland', apiKey }, wireConnection({ lastError: true })],
        ['connectPhoneConnection', { kind: 'bland', apiKey }, wireConnection({ tools: [''] })],
        ['connectPhoneConnection', { kind: 'bland', apiKey }, undefined],
        ['replacePhoneConnectionKey', { kind: 'bland', apiKey }, wireConnection({ secret: apiKey })],
        ['testPhoneConnection', { kind: 'bland' }, { succeeded: true, failure: 'invalid_key', message: 'OK', connection: wireConnection() }],
        ['testPhoneConnection', { kind: 'bland' }, { succeeded: false, failure: 123, message: 'Bad', connection: wireConnection() }],
        ['testPhoneConnection', { kind: 'bland' }, { succeeded: true, failure: null, message: 'OK', connection: wireConnection({ apiKey }) }],
        ['testPhoneConnection', { kind: 'bland' }, { succeeded: true, failure: null, message: 'OK', connection: wireConnection(), authorization: apiKey }],
        ['saveCellularVoice', { choice: null }, wireVoiceOptions(null, { apiKey })],
        [
            'saveCellularVoice',
            { choice: null },
            wireVoiceOptions({
                connectionId: ids.liveConnection,
                connectionName: 'Gemini Live',
                model: 'gemini-2.5-flash-live',
                voice: 'Kore',
                isServer: false,
                isPrivateAddress: false,
                automatic: false,
                token: apiKey,
            }),
        ],
        ['saveCellularVoice', { choice: null }, { listen: null }],
    ]

    for (const [action, args, payload] of cases) {
        const http = {
            spaceId: ids.space,
            async request() {
                return { status: 200, value: payload }
            },
        }
        await assert.rejects(
            handlePhoneConnections(http, action, args),
            (error) => {
                assert.equal(error instanceof PhoneConnectionProblem, true, action)
                assert.equal(`${error.message}\n${error.stack ?? ''}`.includes(apiKey), false, action)
                return true
            },
            action,
        )
    }
})
