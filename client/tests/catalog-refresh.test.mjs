import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { CatalogRefreshProblem, readCatalogRefresh } from '../src/catalogRefresh.ts'
import { catalogRefreshActions, handleCatalogRefresh } from '../src/catalogRefreshHandlers.ts'

const ids = {
    connection: '22222222-2222-4222-8222-222222222222',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function catalogEntry(model, extras = {}) {
    return {
        model,
        displayName: model,
        capabilities: {
            contextSize: 128000,
            maxOutputSize: 8192,
            toolCalling: true,
            streaming: true,
            vision: false,
            reasoning: true,
            reasoningEfforts: ['low', 'high'],
            structuredOutput: false,
            webSearch: false,
            pdfInput: true,
            imageGeneration: false,
            speechToText: false,
            textToSpeech: false,
            realtimeVoice: false,
        },
        price: { inputPerMillion: 1, outputPerMillion: 2, cachedInputPerMillion: null, currency: 'usd' },
        privacyMode: 'private',
        traits: ['chat'],
        state: 'available',
        lastSeenAt: '2026-12-18T18:00:00.000Z',
        operatorSet: ['vision'],
        ...extras,
    }
}

function refresh(overrides = {}) {
    return {
        succeeded: true,
        message: 'Model list refreshed.',
        failure: null,
        models: [catalogEntry('night-planner')],
        ...overrides,
    }
}

function ownerSession(role = 'admin') {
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

test('catalog refresh projections keep the Connections screen shapes and drop prices', () => {
    const listed = readCatalogRefresh(refresh())
    assert.equal(listed.succeeded, true)
    assert.equal(listed.models[0].model, 'night-planner')
    assert.equal(listed.models[0].privacyMode, 'private')
    assert.deepEqual(listed.models[0].operatorSet, ['vision'])
    assert.equal(listed.models[0].capabilities.toolCalling, true)
    assert.equal(listed.models[0].capabilities.pdfInput, true)
    assert.equal('price' in listed.models[0], false)
    assert.equal('traits' in listed.models[0], false)
    assert.equal('message' in listed, false)
    assert.equal('failure' in listed, false)
    const failed = readCatalogRefresh(
        refresh({ succeeded: false, message: 'The provider could not answer.', failure: 'unavailable' }),
    )
    assert.equal(failed.succeeded, false)
    assert.equal(failed.models[0].model, 'night-planner')
})

test('handlers refresh a saved catalog on the v1 path', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/model-connections/${ids.connection}/models/refresh` && method === 'POST') {
            assert.equal(body, undefined)
            return { status: 200, value: refresh() }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleCatalogRefresh(http, 'fetchCatalog', { connection: ids.connection })
    assert.equal(listed.succeeded, true)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [`POST /api/spaces/${ids.space}/model-connections/${ids.connection}/models/refresh`],
    )
})

test('the transport maps fetchCatalog through the chosen space', async () => {
    for (const action of catalogRefreshActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/model-connections/${ids.connection}/models/refresh` && init.method === 'POST') {
            return Response.json(refresh())
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('fetchCatalog', { ...scope, connection: ids.connection })
    assert.equal(listed.models[0].displayName, 'night-planner')
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('a member refresh stays a 403 and a provider miss keeps the saved list', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, connection: ids.connection }
    const member = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path.endsWith('/models/refresh')) {
            return problem(403, 'Owners and admins of this space refresh a catalog.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(member('fetchCatalog', scope), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        return true
    })
    const admin = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path.endsWith('/models/refresh')) {
            return Response.json(refresh({ succeeded: false, message: 'The provider could not answer.' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const kept = await admin('fetchCatalog', scope)
    assert.equal(kept.succeeded, false)
    assert.equal(kept.models.length, 1)
})

test('tenant switching keeps catalog refresh inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, connection: ids.connection }
    const other = { account: 'owner@example.com', space: ids.otherSpace, connection: ids.connection }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/model-connections/${ids.connection}/models/refresh`) {
            await held
            return Response.json(refresh())
        }
        if (path === `/api/spaces/${ids.otherSpace}/model-connections/${ids.connection}/models/refresh`) {
            return Response.json(refresh({ models: [catalogEntry('other-model')] }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('fetchCatalog', { ...scope, space: 'outside' }), /another space/)
    await assert.rejects(request('fetchCatalog', { ...scope, connection: 'not-a-connection' }), /model connection/)
    const pending = request('fetchCatalog', scope)
    const switched = request('fetchCatalog', other)
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.models[0].model, 'other-model')
})

test('unreadable catalog refresh answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/refresh')) return { status: 200, value: { succeeded: true } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleCatalogRefresh(http, 'fetchCatalog', { connection: ids.connection }), CatalogRefreshProblem)
    await assert.rejects(handleCatalogRefresh(http, 'fetchCatalog', {}), /model connection/)
    await assert.rejects(handleCatalogRefresh(http, 'catalog', { connection: ids.connection }), /no HTTP mapping/)
    assert.throws(() => readCatalogRefresh({ succeeded: true, models: [{ model: 'x' }] }), CatalogRefreshProblem)
})
