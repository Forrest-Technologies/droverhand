import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { ModelConnectionProblem } from '../src/modelConnections.ts'
import { handleModelConnections, modelConnectionActions, modelConnectionWrites } from '../src/modelConnectionHandlers.ts'

const ids = {
    connection: '22222222-2222-4222-8222-222222222222',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}
const base = `/api/spaces/${ids.space}/model-connections`
const one = `${base}/${ids.connection}`
const key = `test-${crypto.randomUUID()}`
const scope = { account: 'owner@example.com', space: ids.space }

// The wire summary, with a field no client should ever pass on.
function summary(extras = {}) {
    return {
        id: ids.connection,
        name: 'Sample provider',
        kind: 'openai',
        baseUrl: null,
        hasKey: true,
        status: 'pending',
        defaultModel: null,
        balances: [],
        balanceReadAt: null,
        lastCheckedAt: null,
        signIn: null,
        apiKey: key,
        ...extras,
    }
}

const projected = { id: ids.connection, name: 'Sample provider', kind: 'openai', status: 'pending', hasKey: true }

function provider(kind, extras = {}) {
    return {
        kind,
        displayName: kind,
        keyRule: 'required',
        addressRule: 'fixed',
        addressHint: null,
        keyHint: 'Paste a key.',
        reportsCapabilities: false,
        namedProviders: [],
        signIn: false,
        ...extras,
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

/** A signed-in transport over a fake server. `routes` maps "METHOD /path" to a response. */
async function signedIn(routes) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
                    ],
                })
            }
            const route = `${init.method} ${path}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('provider kinds come from the server and leave sign-in kinds out', async () => {
    const { request } = await signedIn({
        'GET /api/model-provider-kinds': () =>
            Response.json([
                provider('openai'),
                provider('openai_signin', { signIn: true }),
                provider('openai_compatible', { keyRule: 'optional', addressRule: 'required', addressHint: 'Address.' }),
            ]),
    })
    const kinds = await request('modelProviderKinds', scope)
    assert.deepEqual(kinds.map((item) => item.kind), ['openai', 'openai_compatible'])
    assert.deepEqual(kinds[1], {
        kind: 'openai_compatible',
        displayName: 'openai_compatible',
        keyRule: 'optional',
        addressRule: 'required',
        keyHint: 'Paste a key.',
        addressHint: 'Address.',
    })
})

test('a first connection is created, tested and then listed with its models', async () => {
    const ready = summary({ status: 'ready', lastCheckedAt: '2026-12-19T09:00:00Z' })
    const { request, calls } = await signedIn({
        [`POST ${base}`]: () => Response.json(summary(), { status: 201 }),
        [`POST ${one}/test`]: () =>
            Response.json({ succeeded: true, failure: null, message: 'Connected.', connection: ready }),
        [`GET ${base}`]: () => Response.json([ready]),
        [`GET ${one}/models`]: () =>
            Response.json([
                {
                    model: 'sample-model',
                    displayName: 'Sample model',
                    state: 'available',
                    lastSeenAt: '2026-12-19T09:00:00Z',
                    capabilities: { reasoningEfforts: [] },
                },
            ]),
    })
    for (const action of modelConnectionActions) assert.ok(implementedActions.includes(action))

    const created = await request('createModelConnection', {
        ...scope,
        name: 'Sample provider',
        kind: 'openai',
        apiKey: key,
        baseUrl: '  ',
    })
    assert.deepEqual(created, projected)
    assert.deepEqual(calls[0].body, {
        name: 'Sample provider',
        kind: 'openai',
        baseUrl: null,
        apiKey: key,
        defaultModel: null,
    })
    const tested = await request('testModelConnection', { ...scope, connection: created.id })
    assert.equal(tested.succeeded, true)
    assert.equal(tested.failure, null)
    assert.equal(tested.connection.status, 'ready')
    assert.equal(calls[1].body, undefined)
    const listed = await request('connections', scope)
    const models = await request('catalog', { ...scope, connection: created.id })
    assert.equal(listed[0].status, 'ready')
    assert.equal(models[0].model, 'sample-model')
    assert.equal(JSON.stringify([created, tested, listed]).includes(key), false)
})

test('a provider failure resolves so the screen can show the reason', async () => {
    const { request } = await signedIn({
        [`POST ${one}/test`]: () =>
            Response.json({
                succeeded: false,
                failure: 'unreachable',
                message: 'The provider could not be reached.',
                connection: summary({ status: 'failed' }),
            }),
    })
    const tested = await request('testModelConnection', { ...scope, connection: ids.connection })
    assert.equal(tested.succeeded, false)
    assert.equal(tested.failure, 'unreachable')
    assert.equal(tested.connection.status, 'failed')
})

test('re-key and remove use the connection routes and return no secret', async () => {
    const { request, calls } = await signedIn({
        [`PUT ${one}/key`]: () => Response.json(summary()),
        [`DELETE ${one}`]: () => new Response(null, { status: 204 }),
    })
    const replaced = await request('rekeyModelConnection', { ...scope, connection: ids.connection, apiKey: key })
    assert.deepEqual(replaced, projected)
    assert.deepEqual(calls[0].body, { apiKey: key })
    assert.equal(await request('removeModelConnection', { ...scope, connection: ids.connection }), undefined)
    assert.deepEqual(calls.map((call) => call.route), [`PUT ${one}/key`, `DELETE ${one}`])
})

test('refusals keep their status, read plainly and never repeat the key', async () => {
    const cases = [
        [problem(400, 'Paste the key without spaces or line breaks.'), 400, /without spaces/],
        [problem(403, 'Forbidden'), 403, /owners and admins/],
        [new Response(null, { status: 404 }), 404, /no longer available/],
        [problem(503, 'Service Unavailable'), 503, /cannot store keys/],
        [problem(400, `Bad value ${key}`), 400, /refused the request/],
    ]
    for (const [response, status, message] of cases) {
        const { request } = await signedIn({ [`PUT ${one}/key`]: () => response })
        await assert.rejects(
            request('rekeyModelConnection', { ...scope, connection: ids.connection, apiKey: key }),
            (error) => {
                assert.equal(error instanceof ApiError, true)
                assert.equal(error.status, status)
                assert.match(error.message, message)
                assert.equal(`${error.message}${error.stack}${JSON.stringify(error)}`.includes(key), false)
                return true
            },
        )
    }
    const { request } = await signedIn({
        [`DELETE ${one}`]: () => problem(409, '1 bot uses this connection. Choose another model for it first.'),
    })
    await assert.rejects(request('removeModelConnection', { ...scope, connection: ids.connection }), /1 bot uses/)
})

test('a write left over from another space sends nothing and does not switch back', async () => {
    const other = { ...scope, space: ids.otherSpace }
    const { request, calls } = await signedIn({
        [`GET /api/spaces/${ids.otherSpace}/model-connections`]: () => Response.json([]),
    })
    await request('connections', other)
    for (const action of modelConnectionWrites) {
        await assert.rejects(
            request(action, { ...scope, connection: ids.connection, name: 'Stale', kind: 'openai', apiKey: key }),
            /another space/,
        )
    }
    await assert.rejects(
        request('createModelConnection', { ...other, account: 'someone@example.com', name: 'x', kind: 'openai' }),
        /another account/,
    )
    await request('connections', other)
    assert.equal(calls.length, 2)
})

test('switching space during a write rejects its answer', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let reached
    const arrived = new Promise((resolve) => {
        reached = resolve
    })
    const { request } = await signedIn({
        [`POST ${base}`]: async () => {
            reached()
            await held
            return Response.json(summary(), { status: 201 })
        },
        [`GET /api/spaces/${ids.otherSpace}/model-connections`]: () => Response.json([]),
    })
    const pending = request('createModelConnection', { ...scope, name: 'Sample', kind: 'openai', apiKey: key })
    await arrived
    await request('connections', { ...scope, space: ids.otherSpace })
    release()
    await assert.rejects(pending, { message: 'The session changed. Try again.' })
})

test('missing fields and unreadable answers fail closed', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            return { status: 200, value: { succeeded: true } }
        },
    }
    const connection = ids.connection
    await assert.rejects(handleModelConnections(http, 'createModelConnection', { kind: 'openai' }), /name/)
    await assert.rejects(handleModelConnections(http, 'createModelConnection', { name: 'x' }), /provider/)
    await assert.rejects(handleModelConnections(http, 'rekeyModelConnection', { connection, apiKey: ' ' }), /key/)
    await assert.rejects(handleModelConnections(http, 'removeModelConnection', {}), /model connection/)
    await assert.rejects(handleModelConnections(http, 'connections'), /no HTTP mapping/)
    assert.deepEqual(calls, [])
    await assert.rejects(handleModelConnections(http, 'testModelConnection', { connection }), ModelConnectionProblem)
    await assert.rejects(handleModelConnections(http, 'modelProviderKinds'), ModelConnectionProblem)
    await assert.rejects(
        handleModelConnections(http, 'createModelConnection', { name: 'x', kind: 'openai' }),
        ModelConnectionProblem,
    )
})

test('the picker expands the offered presets and keeps personal accounts separate from keys', async () => {
    const { readFileSync } = await import('node:fs')
    const { presetAddress, providerMethod } = await import('../src/providerOptions.ts')
    const catalog = JSON.parse(readFileSync(new URL('../../backend/drover/catalog/kinds.json', import.meta.url)))
    const { request } = await signedIn({ 'GET /api/model-provider-kinds': () => Response.json(catalog) })
    const choices = await request('modelProviderOptions', scope)
    assert.equal(choices.filter((item) => item.signIn).length, 6)
    assert.equal(choices.filter((item) => item.preset).length, 44)
    assert.equal(choices.length, 55)
    assert.deepEqual(choices.filter((item) => item.displayName === 'OpenRouter').map(providerMethod), ['Sign in', 'API key'])
    const samples = {
        alibaba: 'sample', bedrock: 'us-east-1', 'cloudflare-workers-ai': 'a'.repeat(32),
        snowflake: 'sample.region', databricks: 'sample.invalid',
    }
    for (const item of choices.filter((item) => item.blank)) {
        assert.equal(presetAddress(item, 'a@invalid.test/x'), '')
        assert.equal(presetAddress(item, samples[item.preset]), item.address.replace('{blank}', samples[item.preset]))
    }
    const limited = await signedIn({ 'GET /api/model-provider-kinds': () => Response.json([catalog[0]]) })
    assert.deepEqual((await limited.request('modelProviderOptions', scope)).map((v) => v.kind), ['venice'])
})

test('sign-in starts, waits, finishes by return or polling, cancels and disconnects only the current user', async () => {
    const attemptId = crypto.randomUUID()
    const path = base + '/sign-in/' + attemptId
    const signed = summary({ kind: 'poe_signin', signIn: { status: 'active' } })
    let ready = false
    const { request, calls } = await signedIn({
        ['POST ' + base + '/sign-in']: () => Response.json({
            attemptId, address: 'https://example.invalid/login', wait: 'return', token: key,
        }),
        ['GET ' + path]: () => Response.json(ready ? { status: 'done', connection: signed } : { status: 'waiting' }),
        ['POST ' + path + '/finish']: () => Response.json(signed),
        ['DELETE ' + path]: () => new Response(null, { status: 204 }),
        ['DELETE ' + one + '/sign-in']: () => new Response(null, { status: 204 }),
    })
    const start = await request('startModelSignIn', { ...scope, kind: 'poe_signin' })
    assert.equal(start.attemptId, attemptId)
    assert.equal(start.token, undefined)
    assert.equal(calls.at(-1).body.redirectUri, 'http://localhost:53694/auth/callback')
    const args = { ...scope, attemptId }
    assert.equal((await request('readModelSignIn', args)).status, 'waiting')
    const result = await request('finishModelSignIn', { ...args, query: 'http://localhost:53694/auth/callback?code=example&state=sample' })
    assert.deepEqual(calls.at(-1).body, { query: 'code=example&state=sample' })
    assert.equal(result.signInStatus, 'active')
    assert.equal(result.apiKey, undefined)
    ready = true
    assert.deepEqual((await request('readModelSignIn', args)).connection, result)
    await request('cancelModelSignIn', args)
    await request('signOutModel', { ...scope, connection: ids.connection })
    assert.equal(calls.length, 6)
})

test('sign-in rejects unsafe approval links and never echoes return credentials or retries a failure', async () => {
    const attemptId = crypto.randomUUID()
    for (const address of ['http://example.invalid', 'https://person@example.invalid', 'javascript:void(0)']) {
        const { request, calls } = await signedIn({
            ['POST ' + base + '/sign-in']: () => Response.json({ attemptId, wait: 'paste', address }),
            ['POST ' + base + '/sign-in/' + attemptId + '/finish']: () => Response.json({ title: key }, { status: 400 }),
        })
        await assert.rejects(request('startModelSignIn', { ...scope, kind: 'anthropic_signin' }), ModelConnectionProblem)
        await assert.rejects(request('finishModelSignIn', { ...scope, attemptId, query: key }),
            (error) => error.status === 400 && !error.message.includes(key) && !error.conflict)
        assert.equal(calls.length, 2)
    }
})
