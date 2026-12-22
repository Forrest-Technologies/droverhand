import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import { botLevels } from '../src/approvals.ts'
import { DefinitionProblem, StaleDefinition } from '../src/botDefinition.ts'
import { botEditorActions, handleBotEditor } from '../src/botEditorHandlers.ts'
import { locksFromDefaults, readApprovals, readCatalog, readConnections } from '../src/botEditor.ts'
import { botModelChange, botPreferences, modelLimits, patch } from '../src/crewTree.ts'
import { CreateBotError } from '../src/botDefinitionHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    otherConnection: '33333333-3333-4333-8333-333333333333',
    fallbackA: '44444444-4444-4444-8444-444444444444',
    fallbackB: '55555555-5555-4555-8555-555555555555',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

const chain = [
    { connectionId: ids.fallbackA, model: 'first-fallback' },
    { connectionId: ids.fallbackB, model: 'second-fallback' },
]

function detail(overrides = {}) {
    return {
        id: ids.bot,
        name: 'Scout',
        handle: 'scout',
        handleChosen: false,
        avatar: { emoji: null, fileId: null, sheetFileId: null, sheet: null, liveFace: false },
        descriptionForBots: 'Watches the ridge',
        instructions: 'Be brief.',
        modelConnectionId: ids.connection,
        model: 'night-planner',
        modelSettings: {
            temperature: 0.7,
            maxOutputTokens: 4096,
            reasoningEffort: 'low',
            webSearch: 'off',
            structuredOutput: false,
            fallbacks: chain.map((item) => ({ ...item })),
            useSpaceFallbacks: false,
        },
        memorySettings: {
            enabled: false,
            compaction: 'summarization',
            compactAtTokens: null,
            compactAtPercent: null,
            keepRecentMessages: 6,
            maxNoteCharacters: 2000,
            maxNotesCharacters: 20000,
        },
        sandboxPolicy: 'private',
        sandboxSettings: {
            network: 'off',
            allowedHosts: [],
            idleTimeoutMinutes: null,
            desktop: false,
            screenReader: null,
            size: 'standard',
            cpu: null,
            memoryMb: 2048,
        },
        sandboxSharedWith: [],
        status: 'active',
        parentBotId: null,
        depth: 0,
        buildLimits: { maxChildren: null, maxDepthBelow: null },
        runLimits: { maxSteps: 20, maxTokens: null, maxDelegations: 2, maxJudgedChecks: 4 },
        createdByUserId: null,
        createdByBotId: null,
        acceptsBotRequests: true,
        suggestRules: true,
        initiativeAllowed: true,
        voice: null,
        ignoresSpaceInstructions: false,
        approvalLevel: 'space',
        simliFaceId: null,
        talkingAvatarId: null,
        ...overrides,
    }
}

function connection(id, name, extras = {}) {
    return {
        id,
        name,
        kind: 'openai',
        baseUrl: null,
        hasKey: true,
        status: 'ready',
        defaultModel: 'night-planner',
        balances: [],
        balanceReadAt: null,
        lastCheckedAt: null,
        apiKey: 'must-not-leak',
        ...extras,
    }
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
        },
        price: { inputPerMillion: 1, outputPerMillion: 2, cachedInputPerMillion: null, currency: 'usd' },
        privacyMode: null,
        traits: [],
        state: 'available',
        lastSeenAt: '2026-12-18T18:00:00.000Z',
        ...extras,
    }
}

function defaults(overrides = {}) {
    return {
        defaults: {
            modelConnectionId: ids.connection,
            model: 'night-planner',
            memoryEnabled: false,
            memoryChangeable: true,
            voice: null,
            sandboxPolicy: 'none',
            sandboxNetwork: 'off',
            sandboxDesktop: false,
            sandboxChangeable: true,
            maxSteps: null,
            maxTokens: null,
            maxDelegations: null,
            limitsChangeable: true,
            ...overrides,
        },
        openNetworkAllowed: false,
        desktopAllowed: false,
    }
}

function approvals(overrides = {}) {
    return { level: 'writes', locked: false, available: ['writes', 'risky', 'never'], inForce: 'writes', ...overrides }
}

function ownerSession(role = 'owner') {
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

test('Crew gets a new bot id without crypto, as on Android', async () => {
    const saved = Object.getOwnPropertyDescriptor(globalThis, 'crypto')
    Object.defineProperty(globalThis, 'crypto', { value: undefined, configurable: true })
    try {
        const id = await handleBotEditor({ spaceId: ids.space, request: () => assert.fail('no request') }, 'newBot')
        assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    } finally {
        if (saved) Object.defineProperty(globalThis, 'crypto', saved)
    }
})

test('editor projections keep connection secrets out and map catalog, approvals, and locks', () => {
    const listed = readConnections([connection(ids.connection, 'Night')])
    assert.equal(listed[0].id, ids.connection)
    assert.equal(listed[0].hasKey, true)
    assert.equal('apiKey' in listed[0], false)
    const models = readCatalog([catalogEntry('night-planner')])
    assert.equal(models[0].model, 'night-planner')
    assert.equal(models[0].capabilities.toolCalling, true)
    assert.deepEqual(models[0].capabilities.reasoningEfforts, ['low', 'high'])
    const policy = readApprovals(approvals({ available: ['writes', 'risky'], inForce: 'writes', locked: true }))
    assert.equal(policy.levels.find((level) => level.value === 'never')?.allowed, false)
    assert.match(policy.floor, /Ask before risky actions/)
    assert.deepEqual(
        botLevels(policy).map((level) => level.value),
        ['writes'],
    )
    const locks = locksFromDefaults(defaults({ memoryChangeable: false, memoryEnabled: false }))
    assert.equal(locks.memoryChangeable, false)
    assert.equal(locks.sandboxPolicy, 'none')
})

test('the editor creates, loads, edits, and reloads through Crew request shapes', async () => {
    for (const action of botEditorActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space }
    let current = detail()
    const writes = []
    const posts = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/model-connections`) {
            return Response.json([connection(ids.connection, 'Night')])
        }
        if (path === `/api/spaces/${ids.space}/model-connections/${ids.connection}/models`) {
            return Response.json([catalogEntry('night-planner'), catalogEntry('star-map')])
        }
        if (path === `/api/spaces/${ids.space}/approvals`) return Response.json(approvals({ locked: true }))
        if (path === `/api/spaces/${ids.space}/bot-defaults`) return Response.json(defaults())
        if (path === `/api/spaces/${ids.space}/bots` && init.method === 'POST') {
            const body = JSON.parse(init.body)
            posts.push(body)
            current = detail({
                name: body.name,
                instructions: body.instructions,
                modelConnectionId: body.modelConnectionId,
                model: body.model,
            })
            return Response.json(
                {
                    id: ids.bot,
                    name: body.name,
                    handle: 'scout',
                    instructions: body.instructions,
                    modelConnectionId: body.modelConnectionId,
                    model: body.model,
                    status: 'active',
                    parentBotId: null,
                },
                { status: 201 },
            )
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            if (init.method === 'PUT') {
                const body = JSON.parse(init.body)
                writes.push(body)
                current = {
                    ...current,
                    instructions: body.instructions ?? current.instructions,
                    approvalLevel: body.approvalLevel ?? current.approvalLevel,
                    model: body.model ?? current.model,
                    modelSettings: body.modelSettings ?? current.modelSettings,
                    memorySettings: body.memorySettings ?? current.memorySettings,
                }
            }
            return Response.json(current)
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })

    const key = await request('newBot', scope)
    assert.match(key, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i)
    const connections = await request('connections', scope)
    assert.equal(connections[0].name, 'Night')
    assert.equal('apiKey' in connections[0], false)
    const catalog = await request('catalog', { ...scope, connection: ids.connection })
    assert.equal(catalog[1].model, 'star-map')
    const policy = await request('approvals', scope)
    assert.equal(policy.locked, true)
    assert.equal(policy.inForce, 'writes')
    assert.ok(policy.levels.some((level) => level.value === 'writes' && level.allowed))

    const made = await request('makeBot', {
        ...scope,
        name: 'Scout',
        key,
        instructions: 'Be brief.',
        connection: ids.connection,
        model: 'night-planner',
        parent: '',
    })
    assert.equal(made.summary.id, ids.bot)
    assert.equal(posts[0].requestId, key)
    assert.deepEqual(made.definition.modelSettings.fallbacks, chain)

    const loaded = await request('definition', { ...scope, bot: ids.bot })
    assert.equal(loaded.saved.modelSettings.useSpaceFallbacks, false)
    assert.equal(loaded.locks.memoryChangeable, true)
    const change = {
        ...patch(loaded, loaded.name, loaded.descriptionForBots, 'Look twice.', 'risky'),
        ...botModelChange(loaded, loaded.modelConnectionId, 'star-map'),
        ...modelLimits(loaded, { temperature: '0,5' }).patch,
        ...botPreferences(loaded, { memoryEnabled: true }, loaded.emoji ?? ''),
    }
    const updated = await request('updateBot', {
        ...scope,
        bot: ids.bot,
        saved: loaded.saved,
        previousName: loaded.name,
        previousHandle: loaded.handle,
        previousChoice: loaded.handleChosen,
        previousSymbol: loaded.emoji ?? '',
        ...change,
    })
    assert.equal(updated.instructions, 'Look twice.')
    assert.equal(updated.approvalLevel, 'risky')
    assert.equal(updated.model, 'star-map')
    assert.equal(updated.temperature, 0.5)
    assert.equal(updated.memoryEnabled, true)
    assert.deepEqual(updated.modelSettings.fallbacks, chain)
    assert.equal(updated.modelSettings.useSpaceFallbacks, false)
    assert.equal(writes[0].modelSettings.fallbacks.length, 2)
    assert.equal(writes[0].memorySettings.maxNoteCharacters, 2000)
    assert.equal(writes[0].runLimits, null)
    assert.equal(writes[0].sandboxSettings, null)

    const reloaded = await request('definition', { ...scope, bot: ids.bot })
    assert.equal(reloaded.instructions, 'Look twice.')
    assert.deepEqual(reloaded.modelSettings.fallbacks, chain)
    assert.equal(reloaded.modelSettings.maxOutputTokens, 4096)
})

test('tenant switching keeps editor lookups inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/model-connections`) {
            await held
            return Response.json([connection(ids.connection, 'Night')])
        }
        if (path === `/api/spaces/${ids.otherSpace}/model-connections`) {
            return Response.json([connection(ids.otherConnection, 'Day')])
        }
        if (path === `/api/spaces/${ids.otherSpace}/approvals`) {
            return Response.json(approvals({ level: 'risky', inForce: 'risky' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('connections', { ...scope, space: 'outside' }), /another space/)
    await assert.rejects(request('catalog', { ...scope, connection: 'not-a-connection' }), /model connection/)
    const pending = request('connections', scope)
    const switched = request('connections', other)
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed[0].id, ids.otherConnection)
    const policy = await request('approvals', other)
    assert.equal(policy.level, 'risky')
})

test('a member refusal stays a 403 and a catalog miss is not an empty success', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/model-connections`) {
            return Response.json([connection(ids.connection, 'Night')])
        }
        if (path === `/api/spaces/${ids.space}/approvals`) return Response.json(approvals())
        if (path === `/api/spaces/${ids.space}/bot-defaults`) return Response.json(defaults())
        if (path.endsWith('/models')) return problem(404, 'That connection is gone.')
        if (path.endsWith('/definition') || (path.endsWith('/bots') && init.method === 'POST')) {
            return problem(403, 'Owners and admins of this space change its bots.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const connections = await request('connections', scope)
    assert.equal(connections.length, 1)
    const policy = await request('approvals', scope)
    assert.equal(policy.level, 'writes')
    await assert.rejects(request('definition', scope), (error) => error instanceof ApiError && error.status === 403)
    await assert.rejects(
        request('makeBot', {
            ...scope,
            name: 'Scout',
            key: ids.bot,
            instructions: 'Be brief.',
            connection: ids.connection,
            model: 'night-planner',
        }),
        (error) => error instanceof CreateBotError && error.status === 403 && error.reuseRequestId === false,
    )
    await assert.rejects(request('catalog', { ...scope, connection: ids.connection }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
})

test('stale edits, locked defaults, and a retried create keep the original request id', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let current = detail()
    let posts = 0
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bot-defaults`) {
            return Response.json(defaults({ memoryChangeable: false, memoryEnabled: false }))
        }
        if (path === `/api/spaces/${ids.space}/bots` && init.method === 'POST') {
            posts += 1
            const body = JSON.parse(init.body)
            if (posts === 1) return problem(503, 'The server is still starting.')
            assert.equal(body.requestId, ids.bot)
            return Response.json(
                {
                    id: ids.bot,
                    name: 'Scout',
                    handle: 'scout',
                    instructions: 'Be brief.',
                    modelConnectionId: ids.connection,
                    model: 'night-planner',
                    status: 'active',
                    parentBotId: null,
                },
                { status: 201 },
            )
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/definition`) {
            if (init.method === 'PUT') {
                writes.push(JSON.parse(init.body))
                current = { ...current, instructions: writes.at(-1).instructions ?? current.instructions }
            }
            return Response.json(current)
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })

    const loaded = await request('definition', scope)
    current = detail({ instructions: 'Someone else wrote this.' })
    await assert.rejects(
        request('updateBot', { ...scope, saved: loaded.saved, instructions: 'Look twice.' }),
        (error) => error instanceof StaleDefinition && error.fields.includes('instructions'),
    )
    assert.equal(writes.length, 0)

    current = detail()
    await assert.rejects(
        request('updateBot', { ...scope, saved: loaded.saved, memoryEnabled: true }),
        (error) => error instanceof DefinitionProblem && /memory off/.test(error.message),
    )
    assert.equal(writes.length, 0)

    await assert.rejects(
        request('makeBot', {
            ...scope,
            name: 'Scout',
            key: ids.bot,
            instructions: 'Be brief.',
            connection: ids.connection,
            model: 'night-planner',
        }),
        (error) => error instanceof CreateBotError && error.reuseRequestId === true && error.requestId === ids.bot,
    )
    const retried = await request('makeBot', {
        ...scope,
        name: 'Scout',
        key: ids.bot,
        instructions: 'Be brief.',
        connection: ids.connection,
        model: 'night-planner',
    })
    assert.equal(retried.summary.id, ids.bot)
    assert.equal(posts, 2)
    assert.deepEqual(retried.definition.modelSettings.fallbacks, chain)
})

test('a catalog retry after a refusal loads the same connection', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    let reads = 0
    const request = await signedIn(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/model-connections/${ids.connection}/models`) {
            reads += 1
            if (reads === 1) return problem(503, 'The catalog is still loading.')
            return Response.json([catalogEntry('night-planner')])
        }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(request('catalog', { ...scope, connection: ids.connection }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 503)
        return true
    })
    const catalog = await request('catalog', { ...scope, connection: ids.connection })
    assert.equal(catalog[0].model, 'night-planner')
    assert.equal(reads, 2)
})
