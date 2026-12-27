import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryModelActions } from '../src/memoryModelsHandlers.ts'
import {
    memoryConnections,
    memoryModelProblem,
    memoryPrivacy,
    memoryUseWords,
    notServerOwner,
} from '../src/memoryModels.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    connection: '11111111-1111-4111-8111-111111111111',
}
const base = '/api/memory-models'
const scope = { account: 'owner@example.com', space: ids.space }

const chosen = {
    spaceId: ids.space,
    spaceName: 'Sample',
    connectionId: ids.connection,
    connectionName: 'Sample connection',
    model: 'sample-embed',
    dimensions: 1536,
    ready: true,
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
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'owner' },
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

test('the choice is read field by field', async () => {
    const wire = { listening: true, chat: null, embedding: { ...chosen, apiKey: crypto.randomUUID() }, secret: 'x' }
    const { request } = await signedIn({ [`GET ${base}`]: () => Response.json(wire) })
    for (const action of memoryModelActions) assert.ok(implementedActions.includes(action))
    assert.deepEqual(await request('memoryModels', scope), { listening: true, chat: null, embedding: chosen })
})

test('an answer that is not a choice is refused', async () => {
    for (const wire of [null, [], {}, { listening: true, chat: {}, embedding: null },
        { listening: true, chat: null, embedding: { ...chosen, dimensions: 'many' } }]) {
        const { request } = await signedIn({ [`GET ${base}`]: () => Response.json(wire) })
        await assert.rejects(request('memoryModels', scope), /could not be read/)
    }
})

test('a choice names the open space, and a rebuild is asked about before it is sent again', async () => {
    let asked = 0
    const { request, calls } = await signedIn({
        [`PUT ${base}/embedding`]: () => asked++ === 0
            ? problem(409, 'Memory uses sample-old now.')
            : Response.json({ listening: true, chat: null, embedding: chosen }),
    })
    const choice = { ...scope, use: 'embedding', connection: ids.connection, model: ' sample-embed ' }
    assert.deepEqual(await request('chooseMemoryModel', choice), {
        confirm: 'Memory uses sample-old now.',
    })
    const result = await request('chooseMemoryModel', { ...choice, confirm: true })
    assert.deepEqual(result.models.embedding, chosen)
    const sent = { spaceId: ids.space, connectionId: ids.connection, model: 'sample-embed' }
    assert.deepEqual(calls.map(call => call.body), [{ ...sent, confirm: false }, { ...sent, confirm: true }])
})

test('turning a model off names only its use', async () => {
    const { request, calls } = await signedIn({ [`DELETE ${base}/chat`]: () => new Response(null, { status: 204 }) })
    assert.equal(await request('turnOffMemoryModel', { ...scope, use: 'chat' }), undefined)
    assert.deepEqual(calls, [{ route: `DELETE ${base}/chat`, body: undefined }])
})

test('someone who does not own the server is told so, and other refusals keep their words', async () => {
    const { request } = await signedIn({
        [`GET ${base}`]: () => new Response(null, { status: 404 }),
        [`PUT ${base}/chat`]: () => problem(404, 'This model connection is no longer available.'),
        [`PUT ${base}/embedding`]: () => problem(400, 'This model did not answer with an embedding. Check its name.'),
    })
    await assert.rejects(request('memoryModels', scope),
        error => error instanceof ApiError && error.status === 404 && error.message === notServerOwner)
    const choice = { ...scope, connection: ids.connection, model: 'sample' }
    await assert.rejects(request('chooseMemoryModel', { ...choice, use: 'chat' }), /no longer available/)
    await assert.rejects(request('chooseMemoryModel', { ...choice, use: 'embedding' }), /Check its name/)
})

test('a form left open in another space sends nothing', async () => {
    const { request, calls } = await signedIn({
        [`GET ${base}`]: () => Response.json({ listening: false, chat: null, embedding: null }),
    })
    await request('memoryModels', { ...scope, space: ids.otherSpace })
    await assert.rejects(
        request('chooseMemoryModel', { ...scope, use: 'chat', connection: ids.connection, model: 'sample' }),
        /another space/,
    )
    await assert.rejects(request('turnOffMemoryModel', { ...scope, use: 'chat' }), /another space/)
    assert.equal(calls.length, 1)
})

test('an incomplete choice is refused before it is sent', async () => {
    const { request, calls } = await signedIn({})
    await assert.rejects(request('chooseMemoryModel', { ...scope, use: 'voice', connection: ids.connection, model: 'x' }), /chat model/)
    await assert.rejects(request('chooseMemoryModel', { ...scope, use: 'chat', connection: 'x', model: 'x' }), /connection/)
    await assert.rejects(request('chooseMemoryModel', { ...scope, use: 'chat', connection: ids.connection, model: ' ' }), /model/)
    assert.equal(calls.length, 0)
})

test('the page says what is missing for each model', () => {
    assert.equal(memoryModelProblem('chat', chosen), undefined)
    assert.match(memoryModelProblem('embedding', null), /No embedding model chosen/)
    assert.match(memoryModelProblem('chat', null), /No chat model chosen/)
    const gone = { ...chosen, ready: false }
    assert.match(memoryModelProblem('chat', { ...gone, connectionId: null, connectionName: null }), /connection was removed/)
    assert.match(memoryModelProblem('chat', { ...gone, spaceName: null }), /no longer manage/)
    assert.match(memoryModelProblem('chat', gone), /Sample connection is turned off/)
    assert.notEqual(memoryUseWords.chat.missing, memoryUseWords.embedding.missing)
})

test('a plan sign-in and a connection that is turned off are not offered', () => {
    const connection = { id: ids.connection, name: 'Sample', kind: 'openai', status: 'ready', hasKey: true }
    assert.deepEqual(memoryConnections([
        connection,
        { ...connection, kind: 'anthropic_signin' },
        { ...connection, kind: 'openai_signin', signInStatus: 'active' },
        { ...connection, status: 'disabled' },
    ], 'chat'), [connection])
})

test('only a connection whose kind makes embeddings is offered for the embedding model', () => {
    const named = kind => ({ id: kind, name: kind, kind, status: 'ready', hasKey: true })
    const all = ['anthropic', 'gemini', 'openai', 'openai_compatible', 'openai_signin', 'venice'].map(named)
    const kinds = use => memoryConnections(all, use).map(item => item.kind)
    assert.deepEqual(kinds('embedding'), ['openai', 'openai_compatible'])
    assert.deepEqual(kinds('chat'), ['anthropic', 'gemini', 'openai', 'openai_compatible', 'venice'])
    assert.match(memoryUseWords.embedding.none, /OpenAI connection or a compatible endpoint/)
})

test('the page and the chooser both say where private text goes', () => {
    for (const words of ['Private chats', 'every space on this server', 'provider']) {
        assert.ok(memoryPrivacy.includes(words))
    }
    const source = readFileSync(new URL('../src/MemoryModelsSetting.tsx', import.meta.url), 'utf8')
    assert.equal(source.split('<T>{memoryPrivacy}</T>').length, 3)
})
