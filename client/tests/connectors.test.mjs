import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { inspect } from 'node:util'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import { connectorActions } from '../src/connectorHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    computer: '22222222-2222-4222-8222-222222222222',
    bot: '33333333-3333-4333-8333-333333333333',
}

const base = `/api/spaces/${ids.space}/connectors`
const scope = { account: 'owner@example.com', space: ids.space }
const chosen = { ...scope, connectorId: ids.computer, onlyChosenBots: true, botIds: [ids.bot], confirmed: true }
const pairingCode = crypto.randomUUID().slice(0, 14).toUpperCase()

function wireComputer(extras = {}) {
    return {
        id: ids.computer,
        name: 'Study desktop',
        platform: 'linux',
        version: null,
        folders: [{ name: 'site', path: '/home/sample/site' }],
        agents: [],
        allowRoutines: false,
        allowShared: false,
        connected: true,
        lastSeenAt: '2026-12-20T00:15:00Z',
        pairedAt: '2026-12-19T00:15:00Z',
        screen: null,
        onlyChosenBots: false,
        chosenBots: [],
        ...extras,
    }
}

const wirePairing = { connectorId: ids.computer, code: pairingCode, expiresAt: '2026-12-20T00:25:00Z' }

function problem(status, title) {
    return Response.json(
        { status, title },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

async function signedIn(routes, { role = 'member', mode = 'browser', store } = {}) {
    const calls = []
    const request = createApiTransport({
        mode,
        store: store ?? (mode === 'device' ? memoryStore() : undefined),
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
            return respond()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

async function refused(promise) {
    try {
        await promise
    } catch (error) {
        return error
    }
    assert.fail('The action should have been refused.')
}

test('the four computers.page actions are registered and match OpenAPI v1 routes', () => {
    const openApi = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const operations = new Set(['ListConnectors', 'CreateConnectorPairing', 'RemoveConnector', 'SetConnectorBots'])
    const routes = Object.entries(openApi.paths)
        .flatMap(([path, methods]) =>
            Object.entries(methods)
                .filter(([, operation]) => operations.has(operation.operationId))
                .map(([method]) =>
                    `${method.toUpperCase()} ${path.replace('{spaceId}', ids.space).replace('{connectorId}', ids.computer)}`),
        )
        .sort()
    assert.deepEqual(routes, [
        `DELETE ${base}/${ids.computer}`,
        `GET ${base}`,
        `POST ${base}/pairing`,
        `PUT ${base}/${ids.computer}/bots`,
    ])
    assert.deepEqual([...connectorActions], [
        'connectors',
        'createConnectorPairing',
        'removeConnector',
        'setConnectorBots',
    ])
    for (const action of connectorActions) assert.equal(implementedActions.includes(action), true, action)
})

test('a member lists their computers with only the contract fields', async () => {
    const { request, calls } = await signedIn({
        [`GET ${base}`]: () =>
            Response.json([
                wireComputer({ refreshToken: 'ignored-token' }),
                wireComputer({
                    version: '1.2.0',
                    lastSeenAt: null,
                    screen: { width: '1920', height: 1080, platform: 'linux' },
                    onlyChosenBots: true,
                    chosenBots: [{ id: ids.bot, name: 'Scout', extra: 'ignored' }],
                }),
                wireComputer({ chosenBots: null, onlyChosenBots: undefined }),
            ]),
    })
    const computers = await request('connectors', scope)
    assert.deepEqual(computers[0], wireComputer())
    assert.deepEqual(computers[1].screen, { width: 1920, height: 1080, platform: 'linux' })
    assert.deepEqual(computers[1].chosenBots, [{ id: ids.bot, name: 'Scout' }])
    assert.equal(computers[1].onlyChosenBots, true)
    assert.deepEqual(computers[2].chosenBots, [])
    assert.equal(computers[2].onlyChosenBots, false)
    assert.equal(JSON.stringify(computers).includes('ignored'), false)
    assert.deepEqual(calls, [{ route: `GET ${base}`, body: undefined }])

    for (const broken of [{ connected: 'yes' }, { onlyChosenBots: null }, { folders: null }]) {
        const bad = await signedIn({ [`GET ${base}`]: () => Response.json([wireComputer(broken)]) })
        await assert.rejects(bad.request('connectors', scope), /could not be read/)
    }
})

test('a pairing code is returned once, with one request and nothing stored or logged', async (t) => {
    const logged = ['log', 'info', 'warn', 'error', 'debug'].map((name) => t.mock.method(console, name, () => {}))
    const kept = []
    const inner = memoryStore()
    const store = {
        ...inner,
        get: (key) => inner.get(key),
        delete: (key) => inner.delete(key),
        set: (key, value) => {
            kept.push(key, value)
            return inner.set(key, value)
        },
    }
    const { request, calls } = await signedIn(
        { [`POST ${base}/pairing`]: () => Response.json({ ...wirePairing, extra: 'ignored' }, { status: 201 }) },
        { mode: 'device', store },
    )
    assert.deepEqual(await request('createConnectorPairing', scope), wirePairing)
    assert.deepEqual(calls, [{ route: `POST ${base}/pairing`, body: undefined }])
    assert.equal(kept.join(' ').includes(pairingCode), false)
    assert.equal(logged.some((method) => method.mock.callCount() > 0), false)
})

test('pairing failures never repeat server text or the code, and are not retried', async () => {
    const echo = `refused ${pairingCode}`
    const cases = [
        [() => problem(400, echo), 400, 'The server refused the request.'],
        [() => problem(401, echo), 401, 'Sign in before continuing.'],
        [() => problem(403, echo), 403, 'You cannot manage computers in this space.'],
        [() => problem(404, echo), 404, 'That space is no longer available.'],
        [() => problem(500, echo), 500, 'Couldn’t get a pairing code. Try again.'],
        [() => Promise.reject(new TypeError(echo)), 0, 'Couldn’t get a pairing code. Try again.'],
        [() => new Response(`{"code":"${pairingCode}"`, { status: 201 }), 0, 'Couldn’t get a pairing code. Try again.'],
        [
            () => problem(400, 'Local connectors are turned off on this server.'),
            400,
            'Local connectors are turned off on this server.',
        ],
        [
            () => problem(400, 'You can pair at most 10 computers in a space. Remove one first.'),
            400,
            'You can pair at most 10 computers in a space. Remove one first.',
        ],
    ]
    for (const mode of ['browser', 'device']) {
        for (const [respond, status, message] of cases) {
            const { request, calls } = await signedIn({ [`POST ${base}/pairing`]: respond }, { mode })
            const error = await refused(request('createConnectorPairing', scope))
            assert.equal(error instanceof ApiError, true, message)
            assert.equal(error.status, status, message)
            assert.equal(error.message, message)
            assert.equal(inspect(error).includes(pairingCode), false, message)
            assert.equal(calls.length, 1, message)
        }
    }

    const unreadable = await signedIn({
        [`POST ${base}/pairing`]: () => Response.json({ ...wirePairing, expiresAt: null }, { status: 201 }),
    })
    const error = await refused(unreadable.request('createConnectorPairing', scope))
    assert.equal(error.message, 'The server’s pairing code could not be read.')
    assert.equal(inspect(error).includes(pairingCode), false)
})

test('removing a computer needs confirmation and sends one delete', async () => {
    let status = 204
    const { request, calls } = await signedIn({
        [`DELETE ${base}/${ids.computer}`]: () =>
            status === 204 ? new Response(null, { status }) : problem(status, 'Not Found'),
    })
    const args = { ...scope, connectorId: ids.computer }
    for (const confirmed of [undefined, false, 'true', 1]) {
        await assert.rejects(request('removeConnector', { ...args, confirmed }), /Confirm removing/)
    }
    await assert.rejects(request('removeConnector', { ...args, connectorId: '../x', confirmed: true }), /Choose/)
    assert.equal(calls.length, 0)

    assert.equal(await request('removeConnector', { ...args, confirmed: true }), undefined)
    status = 404
    await assert.rejects(request('removeConnector', { ...args, confirmed: true }), {
        status: 404,
        message: 'That computer or space is no longer available.',
    })
    status = 503
    await assert.rejects(request('removeConnector', { ...args, confirmed: true }), {
        status: 503,
        message: 'Couldn’t confirm the change. Reload your computers before trying again.',
    })
    assert.equal(calls.length, 3)
})

test('choosing bots sends the whole confirmed choice and reads the computer back', async () => {
    const saved = wireComputer({ onlyChosenBots: true, chosenBots: [{ id: ids.bot, name: 'Scout' }] })
    let respond = () => Response.json(saved)
    const { request, calls } = await signedIn({ [`PUT ${base}/${ids.computer}/bots`]: () => respond() })
    for (const [broken, message] of [
        [{ confirmed: false }, /Confirm which bots/],
        [{ onlyChosenBots: 'true' }, /only chosen bots/],
        [{ botIds: undefined }, /bots of this space/],
        [{ botIds: ['not-a-bot'] }, /bots of this space/],
        [{ connectorId: undefined }, /one of your computers/],
    ]) {
        await assert.rejects(request('setConnectorBots', { ...chosen, ...broken }), message)
    }
    assert.equal(calls.length, 0)

    assert.deepEqual(await request('setConnectorBots', chosen), saved)
    await request('setConnectorBots', { ...chosen, onlyChosenBots: false })
    assert.deepEqual(calls.map((call) => call.body), [
        { onlyChosenBots: true, botIds: [ids.bot] },
        { onlyChosenBots: false, botIds: [ids.bot] },
    ])

    const gone = 'One of those bots is not in this space. Load the list again and choose.'
    respond = () => problem(400, gone)
    await assert.rejects(request('setConnectorBots', chosen), { status: 400, message: gone })
    assert.equal(calls.length, 3)
})

test('a view left open for another space or account sends nothing', async () => {
    const { request, calls } = await signedIn({ [`GET ${base}`]: () => Response.json([]) })
    await request('connectors', scope)
    for (const action of connectorActions) {
        await assert.rejects(
            request(action, { ...chosen, space: ids.otherSpace }),
            /belongs to another space/,
            action,
        )
        await assert.rejects(
            request(action, { ...chosen, account: 'someone@example.com' }),
            /belongs to another account/,
            action,
        )
    }
    assert.equal(calls.length, 1)
})

test('a code that arrives after the space changed or the person signed out is dropped', async () => {
    for (const change of [
        (request) => request('bots', { account: scope.account, space: ids.otherSpace }),
        (request) => request('logout'),
    ]) {
        let answer
        let arrived
        const sent = new Promise((resolve) => (arrived = resolve))
        const { request } = await signedIn({
            [`GET /api/spaces/${ids.otherSpace}/bots`]: () => Response.json([]),
            [`POST ${base}/pairing`]: () =>
                new Promise((resolve) => {
                    answer = resolve
                    arrived()
                }),
        })
        const pending = refused(request('createConnectorPairing', scope))
        await sent
        await change(request)
        answer(Response.json(wirePairing, { status: 201 }))
        const error = await pending
        assert.equal(error.message, 'The session changed. Try again.')
        assert.equal(inspect(error).includes(pairingCode), false)
    }
})
