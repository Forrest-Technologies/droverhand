import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    ConversationModelProblem,
    chooseBodyOf,
    readChoice,
    threadIdOf,
} from '../src/conversationModel.ts'
import { conversationModelActions, handleConversationModel } from '../src/conversationModelHandlers.ts'

const ids = {
    thread: '16161616-1616-4161-8161-161616161616',
    botConnection: '31313131-3131-4131-8131-313131313131',
    otherConnection: '32323232-3232-4232-8232-323232323232',
    unavailable: '33333333-3333-4333-8333-333333333333',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function choice(overrides = {}) {
    return {
        botModel: 'reasoner',
        botModelName: 'Reasoner',
        botModelConnectionId: ids.botConnection,
        chosen: null,
        chosenConnectionId: null,
        reasoningEffort: null,
        webSearch: null,
        models: [
            {
                name: 'Reasoner',
                model: 'reasoner',
                provider: 'Sample Provider',
                kindName: 'Sample',
                connectionId: ids.botConnection,
                reasoningEfforts: ['low', 'medium', 'high'],
                webSearch: true,
            },
            {
                name: 'Fast',
                model: 'fast',
                provider: 'Other Provider',
                connectionId: ids.otherConnection,
                reasoningEfforts: null,
                webSearch: false,
            },
        ],
        unavailable: [
            {
                connectionId: ids.unavailable,
                name: 'Needs sign-in',
                kindName: 'Sample',
                problem: 'Sign in to this connection first.',
                action: 'sign-in',
            },
        ],
        ...overrides,
    }
}

function ownerSession(role = 'member') {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
        ],
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(fetchImpl, extras = {}) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: fetchImpl,
        ...extras,
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return request
}

function client(respond) {
    const calls = []
    return {
        calls,
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return respond({ method, path, body, calls })
        },
    }
}

test('model projections keep the Chat and Options screen shapes, including a cleared override', () => {
    assert.equal(threadIdOf({ thread: ids.thread }), ids.thread)
    assert.deepEqual(chooseBodyOf({}), {
        model: null,
        connectionId: null,
        reasoningEffort: null,
        webSearch: null,
    })
    assert.deepEqual(
        chooseBodyOf({
            model: 'fast',
            connection: ids.otherConnection,
            effort: '',
            search: 'automatic',
        }),
        {
            model: 'fast',
            connectionId: ids.otherConnection,
            reasoningEffort: '',
            webSearch: 'automatic',
        },
    )
    const listed = readChoice(choice())
    assert.equal('chosen' in listed, false)
    assert.equal('chosenConnectionId' in listed, false)
    assert.equal('reasoningEffort' in listed, false)
    assert.equal('webSearch' in listed, false)
    assert.equal(listed.botModel, 'reasoner')
    assert.equal(listed.botModelName, 'Reasoner')
    assert.equal(listed.botModelConnectionId, ids.botConnection)
    assert.deepEqual(listed.models[0], {
        name: 'Reasoner',
        model: 'reasoner',
        provider: 'Sample Provider',
        kindName: 'Sample',
        connectionId: ids.botConnection,
        reasoningEfforts: ['low', 'medium', 'high'],
        webSearch: true,
    })
    assert.equal(listed.models[1].webSearch, false)
    assert.equal('reasoningEfforts' in listed.models[1], false)
    assert.deepEqual(listed.unavailable, [
        { name: 'Needs sign-in', problem: 'Sign in to this connection first.', connectionId: ids.unavailable },
    ])
    const overridden = readChoice(
        choice({
            chosen: 'fast',
            chosenConnectionId: ids.otherConnection,
            reasoningEffort: '',
            webSearch: 'off',
        }),
    )
    assert.equal(overridden.chosen, 'fast')
    assert.equal(overridden.chosenConnectionId, ids.otherConnection)
    assert.equal(overridden.reasoningEffort, '')
    assert.equal(overridden.webSearch, 'off')
    const chatName =
        listed.models.find((item) => item.model === listed.chosen)?.name || listed.chosen || listed.botModelName
    assert.equal(chatName, 'Reasoner')
})

test('handlers list models and choose or clear an override on all-connections paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/models?allConnections=true` && method === 'GET') {
            return { status: 200, value: choice() }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/model?allConnections=true` && method === 'PUT') {
            if (body.model == null) {
                assert.deepEqual(body, { model: null, connectionId: null, reasoningEffort: null, webSearch: null })
                return { status: 200, value: choice() }
            }
            assert.deepEqual(body, {
                model: 'fast',
                connectionId: ids.otherConnection,
                reasoningEffort: 'high',
                webSearch: 'on',
            })
            return {
                status: 200,
                value: choice({
                    chosen: 'fast',
                    chosenConnectionId: ids.otherConnection,
                    reasoningEffort: 'high',
                    webSearch: 'on',
                }),
            }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleConversationModel(http, 'models', { thread: ids.thread })
    assert.equal(listed.botModelName, 'Reasoner')
    const chosen = await handleConversationModel(http, 'choose', {
        thread: ids.thread,
        model: 'fast',
        connection: ids.otherConnection,
        effort: 'high',
        search: 'on',
    })
    assert.equal(chosen.chosen, 'fast')
    assert.equal(chosen.chosenConnectionId, ids.otherConnection)
    const cleared = await handleConversationModel(http, 'choose', { thread: ids.thread, effort: null, search: null })
    assert.equal('chosen' in cleared, false)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `GET /api/spaces/${ids.space}/threads/${ids.thread}/models?allConnections=true`,
            `PUT /api/spaces/${ids.space}/threads/${ids.thread}/model?allConnections=true`,
            `PUT /api/spaces/${ids.space}/threads/${ids.thread}/model?allConnections=true`,
        ],
    )
})

test('the transport maps Chat and Options model actions through the chosen space', async () => {
    for (const action of conversationModelActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname + new URL(url).search
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/models?allConnections=true` && init.method === 'GET') {
            return Response.json(choice())
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/model?allConnections=true` && init.method === 'PUT') {
            writes.push(JSON.parse(init.body))
            const body = JSON.parse(init.body)
            if (body.model == null) return Response.json(choice())
            return Response.json(
                choice({
                    chosen: body.model,
                    chosenConnectionId: body.connectionId,
                    reasoningEffort: body.reasoningEffort,
                    webSearch: body.webSearch,
                }),
            )
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('models', { ...scope, thread: ids.thread })
    assert.equal(listed.models[0].name, 'Reasoner')
    const chosen = await request('choose', {
        ...scope,
        thread: ids.thread,
        model: 'fast',
        connection: ids.otherConnection,
        effort: 'high',
        search: 'on',
    })
    const named =
        chosen.models.find((item) => item.model === chosen.chosen && item.connectionId === chosen.chosenConnectionId)?.name ||
        chosen.botModelName
    assert.equal(named, 'Fast')
    const cleared = await request('choose', { ...scope, thread: ids.thread, effort: null, search: null })
    assert.equal(cleared.chosen, undefined)
    assert.equal(cleared.botModelName, 'Reasoner')
    assert.deepEqual(writes, [
        { model: 'fast', connectionId: ids.otherConnection, reasoningEffort: 'high', webSearch: 'on' },
        { model: null, connectionId: null, reasoningEffort: null, webSearch: null },
    ])
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('tenant switching keeps conversation models inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname + new URL(url).search
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/models?allConnections=true`) {
            await held
            return Response.json(choice())
        }
        if (path === `/api/spaces/${ids.otherSpace}/threads/${ids.thread}/models?allConnections=true`) {
            return Response.json(choice({ botModelName: 'Other Reasoner' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('models', { ...scope, space: 'outside', thread: ids.thread }), /another space/)
    await assert.rejects(request('models', { ...scope, thread: 'not-a-thread' }), /conversation first/)
    await assert.rejects(
        request('choose', { ...scope, thread: ids.thread, model: 'fast', connection: 'not-a-connection' }),
        /model connection of this space/,
    )
    const pending = request('models', { ...scope, thread: ids.thread })
    const switched = request('models', { ...other, thread: ids.thread })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.botModelName, 'Other Reasoner')
})

test('signed-out, refused, and missing conversation models keep the server status', async () => {
    const closed = createApiTransport({
        mode: 'browser',
        fetch: async () => {
            throw new Error('network')
        },
    })
    await assert.rejects(closed('models', { account: 'owner@example.com', space: ids.space, thread: ids.thread }), /Sign in before continuing/)
    const scope = { account: 'owner@example.com', space: ids.space, thread: ids.thread }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/models`) {
            return problem(404, 'Not Found')
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/model`) {
            return problem(400, 'Wait for this reply to finish before changing its model provider.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('models', scope), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    await assert.rejects(request('choose', { ...scope, model: 'fast', connection: ids.otherConnection }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        assert.match(error.message, /changing its model provider/)
        return true
    })
})

test('unreadable model answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.includes('/models')) return { status: 200, value: { botModel: 'reasoner' } }
        if (path.includes('/model')) return { status: 200, value: { models: [] } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleConversationModel(http, 'models', { thread: ids.thread }), ConversationModelProblem)
    await assert.rejects(handleConversationModel(http, 'choose', { thread: ids.thread }), ConversationModelProblem)
    await assert.rejects(handleConversationModel(http, 'choose', { thread: ids.thread, search: 'maybe' }), /web search/)
    await assert.rejects(handleConversationModel(http, 'catalog', { thread: ids.thread }), /no HTTP mapping/)
    assert.throws(() => readChoice({ botModel: 'reasoner', botModelName: 'Reasoner', models: [{}] }), ConversationModelProblem)
})
