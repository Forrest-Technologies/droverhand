import test from 'node:test'
import assert from 'node:assert/strict'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { DecisionModelProblem } from '../src/decisionModel.ts'
import { handleDecisionModel, decisionModelActions, decisionModelWrites } from '../src/decisionModelHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}
const base = `/api/spaces/${ids.space}/decision-model`
const key = `test-${crypto.randomUUID()}`
const scope = { account: 'owner@example.com', space: ids.space }

// The wire connection, with a field no client should ever pass on.
function connection(extras = {}) {
    return {
        kind: 'cloudflare_workers_ai',
        displayName: 'Cloudflare Workers AI',
        address: null,
        account: 'sample-account',
        model: 'clef-flash',
        hasKey: true,
        status: 'pending',
        testedAt: null,
        lastError: null,
        inputPricePerMillion: 0.15,
        apiKey: key,
        ...extras,
    }
}

const projected = {
    kind: 'cloudflare_workers_ai',
    displayName: 'Cloudflare Workers AI',
    address: null,
    accountId: 'sample-account',
    model: 'clef-flash',
    hasKey: true,
    status: 'pending',
    testedAt: null,
    lastError: null,
    inputPricePerMillion: 0.15,
}

const kind = {
    kind: 'cloudflare_workers_ai',
    displayName: 'Cloudflare Workers AI',
    addressRule: 'account',
    keyRule: 'required',
    defaultModel: 'clef-flash',
    modelChoices: ['clef-flash', 'clef'],
    addressLabel: null,
    keyLabel: 'API token',
}

function state(extras = {}) {
    return {
        connection: connection(),
        judgedRules: 2,
        kinds: [kind],
        judgedRulesAllowed: true,
        fastComputerUse: false,
        fastComputerUseAllowed: true,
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

test('the state is read field by field and no key reaches the screen', async () => {
    const { request } = await signedIn({ [`GET ${base}`]: () => Response.json(state({ apiKey: key })) })
    for (const action of decisionModelActions) assert.ok(implementedActions.includes(action))
    const read = await request('decisionModel', scope)
    assert.deepEqual(read, {
        connection: projected,
        judgedRules: 2,
        judgedRulesAllowed: true,
        fastComputerUse: false,
        fastComputerUseAllowed: true,
        kinds: [kind],
    })
    assert.equal(JSON.stringify(read).includes(key), false)
})

test('a space with no model reads as none, and left-out opt-in fields read as off', async () => {
    const bare = state({ connection: null, kinds: [] })
    delete bare.fastComputerUse
    delete bare.fastComputerUseAllowed
    const { request } = await signedIn({ [`GET ${base}`]: () => Response.json(bare) })
    const read = await request('decisionModel', scope)
    assert.equal(read.connection, null)
    assert.equal(read.fastComputerUse, false)
    assert.equal(read.fastComputerUseAllowed, false)
})

test('saving sends the provider account id apart from the signed-in account', async () => {
    const { request, calls } = await signedIn({ [`PUT ${base}`]: () => Response.json(connection()) })
    const saved = await request('setDecisionModel', {
        ...scope,
        kind: 'cloudflare_workers_ai',
        model: 'clef-flash',
        accountId: 'sample-account',
        address: '  ',
        apiKey: key,
        inputPricePerMillion: '0.15',
    })
    assert.deepEqual(saved, projected)
    assert.deepEqual(calls[0].body, {
        kind: 'cloudflare_workers_ai',
        model: 'clef-flash',
        address: null,
        account: 'sample-account',
        apiKey: key,
        inputPricePerMillion: 0.15,
    })
    await request('setDecisionModel', { ...scope, kind: 'typesafe', model: 'jev-latest', inputPricePerMillion: '' })
    assert.deepEqual(calls[1].body, {
        kind: 'typesafe',
        model: 'jev-latest',
        address: null,
        account: null,
        apiKey: null,
        inputPricePerMillion: null,
    })
})

test('test, re-key, opt-in and remove use their own routes', async () => {
    const ready = connection({ status: 'ready', testedAt: '2026-12-19T09:00:00Z' })
    const { request, calls } = await signedIn({
        [`POST ${base}/test`]: () =>
            Response.json({ succeeded: true, failure: null, message: 'Connected.', connection: ready }),
        [`PUT ${base}/key`]: () => Response.json(connection()),
        [`PUT ${base}/fast-computer-use`]: () => Response.json({ enabled: true }),
        [`DELETE ${base}`]: () => new Response(null, { status: 204 }),
    })
    const tested = await request('testDecisionModel', scope)
    assert.equal(tested.succeeded, true)
    assert.equal(tested.connection.status, 'ready')
    const replaced = await request('rekeyDecisionModel', { ...scope, apiKey: key })
    assert.deepEqual(replaced, projected)
    assert.deepEqual(await request('setFastComputerUse', { ...scope, enabled: true }), { enabled: true })
    assert.equal(await request('removeDecisionModel', scope), undefined)
    assert.deepEqual(calls, [
        { route: `POST ${base}/test`, body: undefined },
        { route: `PUT ${base}/key`, body: { apiKey: key } },
        { route: `PUT ${base}/fast-computer-use`, body: { enabled: true } },
        { route: `DELETE ${base}`, body: undefined },
    ])
    assert.equal(JSON.stringify([tested, replaced]).includes(key), false)
})

test('a provider failure resolves so the screen can show the reason', async () => {
    const { request } = await signedIn({
        [`POST ${base}/test`]: () =>
            Response.json({
                succeeded: false,
                failure: 'unreachable',
                message: 'The provider could not be reached.',
                connection: connection({ status: 'failed', lastError: 'The provider could not be reached.' }),
            }),
    })
    const tested = await request('testDecisionModel', scope)
    assert.equal(tested.succeeded, false)
    assert.equal(tested.failure, 'unreachable')
    assert.equal(tested.connection.lastError, 'The provider could not be reached.')
})

test('refusals keep their status, read plainly and never repeat the key', async () => {
    const cases = [
        ['rekeyDecisionModel', 'PUT', '/key', problem(400, 'Paste the key without spaces or line breaks.'), 400, /without spaces/],
        ['rekeyDecisionModel', 'PUT', '/key', problem(400, `Bad value ${key}`), 400, /refused the request/],
        ['rekeyDecisionModel', 'PUT', '/key', problem(403, 'Forbidden'), 403, /owners and admins/],
        ['rekeyDecisionModel', 'PUT', '/key', new Response(null, { status: 404 }), 404, /no longer available/],
        ['rekeyDecisionModel', 'PUT', '/key', problem(503, 'Service Unavailable'), 503, /stored keys/],
        ['testDecisionModel', 'POST', '/test', new Response(null, { status: 404 }), 404, /Reload it/],
        ['setFastComputerUse', 'PUT', '/fast-computer-use', problem(400, 'Fast computer use is turned off on this server.'), 400, /turned off/],
    ]
    for (const [action, method, rest, response, status, message] of cases) {
        const { request } = await signedIn({ [`${method} ${base}${rest}`]: () => response })
        await assert.rejects(request(action, { ...scope, apiKey: key, enabled: true }), (error) => {
            assert.equal(error instanceof ApiError, true)
            assert.equal(error.status, status)
            assert.match(error.message, message)
            assert.equal(`${error.message}${error.stack}${JSON.stringify(error)}`.includes(key), false)
            return true
        })
    }
})

test('a write left over from another space sends nothing and does not switch back', async () => {
    const other = { ...scope, space: ids.otherSpace }
    const elsewhere = `GET /api/spaces/${ids.otherSpace}/decision-model`
    const { request, calls } = await signedIn({ [elsewhere]: () => Response.json(state({ connection: null })) })
    await request('decisionModel', other)
    for (const action of decisionModelWrites) {
        await assert.rejects(
            request(action, { ...scope, kind: 'typesafe', model: 'jev-latest', apiKey: key, enabled: false }),
            /another space/,
        )
    }
    await assert.rejects(
        request('removeDecisionModel', { ...other, account: 'someone@example.com' }),
        /another account/,
    )
    await request('decisionModel', other)
    assert.deepEqual(calls.map((call) => call.route), [elsewhere, elsewhere])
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
        [`PUT ${base}`]: async () => {
            reached()
            await held
            return Response.json(connection())
        },
        [`GET /api/spaces/${ids.otherSpace}/decision-model`]: () => Response.json(state({ connection: null })),
    })
    const pending = request('setDecisionModel', { ...scope, kind: 'typesafe', model: 'jev-latest', apiKey: key })
    await arrived
    await request('decisionModel', { ...scope, space: ids.otherSpace })
    release()
    await assert.rejects(pending, { message: 'The session changed. Try again.' })
})

test('missing fields and unreadable answers fail closed', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            return { status: 200, value: { succeeded: true, enabled: 'yes' } }
        },
    }
    const model = { kind: 'typesafe', model: 'jev-latest' }
    await assert.rejects(handleDecisionModel(http, 'setDecisionModel', { model: 'x' }), /provider/)
    await assert.rejects(handleDecisionModel(http, 'setDecisionModel', { kind: 'typesafe' }), /model/)
    for (const inputPricePerMillion of ['free', -1, 1_000_001, Number.NaN]) {
        await assert.rejects(
            handleDecisionModel(http, 'setDecisionModel', { ...model, inputPricePerMillion }),
            /price/,
        )
    }
    await assert.rejects(handleDecisionModel(http, 'rekeyDecisionModel', { apiKey: ' ' }), /key/)
    await assert.rejects(handleDecisionModel(http, 'setFastComputerUse', { enabled: 'true' }), /fast computer use/)
    assert.deepEqual(calls, [])
    for (const action of ['decisionModel', 'testDecisionModel']) {
        await assert.rejects(handleDecisionModel(http, action), DecisionModelProblem)
    }
    await assert.rejects(handleDecisionModel(http, 'setDecisionModel', model), DecisionModelProblem)
    await assert.rejects(handleDecisionModel(http, 'setFastComputerUse', { enabled: true }), DecisionModelProblem)
})
