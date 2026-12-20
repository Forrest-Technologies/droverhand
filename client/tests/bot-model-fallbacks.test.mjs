import test from 'node:test'
import assert from 'node:assert/strict'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import { handleBotDefinition } from '../src/botDefinitionHandlers.ts'
import { ApiError } from '../src/http.ts'
import { DefinitionProblem, StaleDefinition, draftFrom, previewDefinition, readBotDetail, updateRequest } from '../src/botDefinition.ts'
import {
    StaleFallbacks,
    addFallback,
    applyBotFallbackEdit,
    applySpaceFallbackEdit,
    botFallbackSaveProblem,
    fallbackSource,
    listProblem,
    moveFallback,
    projectBotFallbacks,
    projectSpaceFallbacks,
    readBotModelChain,
    readSpaceFallbacks,
    removeFallback,
    resolveFallbacks,
    spaceFallbackSaveProblem,
} from '../src/botModelFallbacks.ts'
import {
    botModelFallbackActions,
    handleBotModelFallbacks,
    loadBotFallbacks,
    loadBotModelChain,
    loadSpaceFallbackList,
    saveBotFallbacks,
    saveSpaceFallbacks,
} from '../src/botModelFallbacksHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    other: '12121212-1212-4121-8121-121212121212',
    connection: '22222222-2222-4222-8222-222222222222',
    fallbackA: '33333333-3333-4333-8333-333333333333',
    fallbackB: '44444444-4444-4444-8444-444444444444',
    space: '99999999-9999-4999-8999-999999999999',
}

const own = [
    { connectionId: ids.fallbackA, model: 'first-fallback' },
    { connectionId: ids.fallbackB, model: 'second-fallback' },
]
const spaceList = [{ connectionId: ids.connection, model: 'space-fallback' }]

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
            webSearch: 'automatic',
            structuredOutput: true,
            fallbacks: own.map((item) => ({ ...item })),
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

function saved(overrides) {
    return readBotDetail(detail(overrides))
}

function chain(models) {
    return {
        models: models.map((item, index) => ({
            connectionId: item.connectionId,
            connectionName: item.connectionName ?? 'Night',
            connectionStatus: 'ready',
            model: item.model,
            displayName: item.displayName ?? item.model,
            capabilities: { tools: true, vision: false, contextTokens: 128000, structuredOutput: true },
            prices: { input: 1, output: 2, currency: 'USD' },
            privacyMode: null,
            mismatches: index === 0 ? [] : ['Cannot read images.'],
        })),
    }
}

function client(respond, spaceId = ids.space) {
    const calls = []
    return {
        calls,
        spaceId,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return respond({ method, path, body, calls })
        },
    }
}

const definitionPath = `/api/spaces/${ids.space}/bots/${ids.bot}/definition`
const chainPath = `/api/spaces/${ids.space}/bots/${ids.bot}/model-chain`
const spaceFallbacksPath = `/api/spaces/${ids.space}/model-fallbacks`
const connectionsPath = `/api/spaces/${ids.space}/model-connections`
const modelsPath = `/api/spaces/${ids.space}/models`
const defaultsPath = `/api/spaces/${ids.space}/bot-defaults`

function defaults() {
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
        },
        openNetworkAllowed: false,
        desktopAllowed: false,
    }
}

function connections() {
    return [
        { id: ids.connection, name: 'Night', kind: 'openai', status: 'ready', hasKey: true },
        { id: ids.fallbackA, name: 'Ridge', kind: 'openai', status: 'ready', hasKey: true },
        { id: ids.fallbackB, name: 'Pass', kind: 'openai', status: 'ready', hasKey: true },
    ]
}

function spaceModels() {
    return {
        models: [
            { connectionId: ids.connection, model: 'night-planner', name: 'Night planner', favorite: true, reasoningEfforts: [], webSearch: false },
            { connectionId: ids.connection, model: 'space-fallback', name: 'Space fallback', favorite: false, reasoningEfforts: [], webSearch: false },
            { connectionId: ids.fallbackA, model: 'first-fallback', name: 'First fallback', favorite: false, reasoningEfforts: [], webSearch: false },
            { connectionId: ids.fallbackB, model: 'second-fallback', name: 'Second fallback', favorite: false, reasoningEfforts: [], webSearch: false },
            { connectionId: ids.fallbackA, model: 'third-fallback', name: 'Third fallback', favorite: false, reasoningEfforts: [], webSearch: false },
        ],
        unavailable: [],
    }
}

function fallbackHttp(state) {
    return client(async ({ method, path, body }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET' && path === connectionsPath) return { status: 200, value: connections() }
        if (method === 'GET' && path === modelsPath) return { status: 200, value: spaceModels() }
        if (method === 'GET' && path === definitionPath) return { status: 200, value: state.bot }
        if (method === 'GET' && path === spaceFallbacksPath) return { status: 200, value: { fallbacks: state.space } }
        if (method === 'GET' && path === chainPath) {
            const settings = state.bot.modelSettings
            const fallbacks = settings.fallbacks.length > 0 ? settings.fallbacks : settings.useSpaceFallbacks ? state.space : []
            return {
                status: 200,
                value: chain([{ connectionId: state.bot.modelConnectionId, model: state.bot.model }, ...fallbacks]),
            }
        }
        if (method === 'PUT' && path === definitionPath) {
            state.writes.push({ path, body })
            state.bot = {
                ...state.bot,
                modelSettings: body.modelSettings ?? state.bot.modelSettings,
                memorySettings: body.memorySettings ?? state.bot.memorySettings,
                instructions: body.instructions ?? state.bot.instructions,
            }
            return { status: 200, value: state.bot }
        }
        if (method === 'PUT' && path === spaceFallbacksPath) {
            state.writes.push({ path, body })
            state.space = body.fallbacks
            return { status: 200, value: { fallbacks: state.space } }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
}

test('space fallbacks and the model chain fail closed when the server answer cannot be read', () => {
    assert.deepEqual(readSpaceFallbacks({ fallbacks: spaceList }).fallbacks, spaceList)
    assert.throws(() => readSpaceFallbacks({}), DefinitionProblem)
    assert.throws(() => readSpaceFallbacks({ fallbacks: [{ model: 'x' }] }), DefinitionProblem)
    const parsed = readBotModelChain(chain([{ connectionId: ids.connection, model: 'night-planner' }]))
    assert.equal(parsed.models[0].displayName, 'night-planner')
    assert.equal(parsed.models[0].capabilities.tools, true)
    assert.throws(() => readBotModelChain({ models: [{}] }), DefinitionProblem)
})

test('a bot list wins, an empty inheriting list uses the space list, and an opt-out keeps none', () => {
    const bot = saved()
    assert.deepEqual(resolveFallbacks(bot.modelSettings, spaceList), own)
    assert.equal(fallbackSource(bot.modelSettings, spaceList), 'bot')
    const inherited = saved({ modelSettings: { ...detail().modelSettings, fallbacks: [], useSpaceFallbacks: true } })
    assert.deepEqual(resolveFallbacks(inherited.modelSettings, spaceList), spaceList)
    assert.equal(fallbackSource(inherited.modelSettings, spaceList), 'space')
    const opted = saved({ modelSettings: { ...detail().modelSettings, fallbacks: [], useSpaceFallbacks: false } })
    assert.deepEqual(resolveFallbacks(opted.modelSettings, spaceList), [])
    assert.equal(fallbackSource(opted.modelSettings, spaceList), 'none')
    const projection = projectBotFallbacks(inherited, { spaceFallbacks: spaceList, chain: readBotModelChain(chain([{ connectionId: ids.connection, model: 'night-planner' }, ...spaceList])) })
    assert.equal(projection.scope, 'bot')
    assert.equal(projection.inheritsSpace, true)
    assert.equal(projection.listEditable, false)
    assert.equal(projection.rows[0].model, 'space-fallback')
    assert.equal(projection.rows[0].canRemove, false)
    assert.equal(projection.inherit.value, true)
    assert.equal(projection.chain.models[1].model, 'space-fallback')
})

test('add, remove, and reorder keep an ordered bot draft and refuse a sixth entry or the primary model', () => {
    const bot = saved()
    const added = applyBotFallbackEdit(bot, {}, { add: { connectionId: ids.fallbackA, model: 'third-fallback' } })
    assert.deepEqual(previewDefinition(bot, added).modelSettings.fallbacks.map((item) => item.model), [
        'first-fallback',
        'second-fallback',
        'third-fallback',
    ])
    const moved = applyBotFallbackEdit(bot, added, { move: { from: 2, to: 0 } })
    assert.equal(previewDefinition(bot, moved).modelSettings.fallbacks[0].model, 'third-fallback')
    const removed = applyBotFallbackEdit(bot, moved, { remove: 1 })
    assert.deepEqual(previewDefinition(bot, removed).modelSettings.fallbacks.map((item) => item.model), [
        'third-fallback',
        'second-fallback',
    ])
    assert.equal(listProblem(addFallback(own, { connectionId: ids.connection, model: 'night-planner' }), { connectionId: ids.connection, model: 'night-planner' }), 'A fallback model cannot repeat the primary model.')
    assert.equal(
        listProblem(
            [1, 2, 3, 4, 5, 6].map((n) => ({ connectionId: ids.fallbackA, model: `model-${n}` })),
            { connectionId: ids.connection, model: 'night-planner' },
        ),
        'Choose at most 5 fallback models.',
    )
    assert.equal(listProblem([...own, own[0]], null), 'A fallback model can appear only once.')
    assert.throws(() => removeFallback(own, 9), DefinitionProblem)
    assert.throws(() => moveFallback(own, 0, 4), DefinitionProblem)
})

test('the space inheritance toggle copies or clears the bot list so the effective chain follows v1', () => {
    const inherited = saved({ modelSettings: { ...detail().modelSettings, fallbacks: [], useSpaceFallbacks: true } })
    const ownAgain = applyBotFallbackEdit(inherited, {}, { inheritSpace: false }, spaceList)
    const preview = previewDefinition(inherited, ownAgain)
    assert.equal(preview.modelSettings.useSpaceFallbacks, false)
    assert.deepEqual(preview.modelSettings.fallbacks, spaceList)
    const edited = applyBotFallbackEdit(inherited, {}, { add: { connectionId: ids.fallbackA, model: 'first-fallback' } }, spaceList)
    const next = previewDefinition(inherited, edited)
    assert.equal(next.modelSettings.useSpaceFallbacks, false)
    assert.deepEqual(next.modelSettings.fallbacks.map((item) => item.model), ['space-fallback', 'first-fallback'])
    const back = applyBotFallbackEdit(saved(), {}, { inheritSpace: true }, spaceList)
    const cleared = previewDefinition(saved(), back)
    assert.equal(cleared.modelSettings.useSpaceFallbacks, true)
    assert.deepEqual(cleared.modelSettings.fallbacks, [])
    assert.deepEqual(resolveFallbacks(cleared.modelSettings, spaceList), spaceList)
})

test('space draft edits stay on the space list and do not invent a bot primary check', () => {
    const moved = applySpaceFallbackEdit(spaceList, { add: { connectionId: ids.fallbackA, model: 'first-fallback' } })
    assert.equal(moved.length, 2)
    const reordered = applySpaceFallbackEdit(moved, { move: { from: 1, to: 0 } })
    assert.equal(reordered[0].model, 'first-fallback')
    const projection = projectSpaceFallbacks(reordered, {}, spaceList)
    assert.equal(projection.scope, 'space')
    assert.equal(projection.dirty, true)
    assert.equal(projection.rows[0].canMoveUp, false)
    assert.equal(spaceFallbackSaveProblem([{ connectionId: ids.connection, model: 'night-planner' }]), null)
    assert.equal(
        botFallbackSaveProblem(saved(), { modelSettings: { fallbacks: [{ connectionId: ids.connection, model: 'night-planner' }] } }),
        'A fallback model cannot repeat the primary model.',
    )
})

test('bot fallback save keeps unrelated definition fields and writes the ordered list', async () => {
    const state = { bot: detail(), space: spaceList.map((item) => ({ ...item })), writes: [] }
    const http = fallbackHttp(state)
    const loaded = await loadBotFallbacks(http, ids.bot)
    assert.equal(loaded.scope, 'bot')
    assert.equal(loaded.projection.rows[0].label, 'First fallback')
    assert.equal(loaded.chain.models[0].model, 'night-planner')
    assert.equal(loaded.definition.temperature, 0.7)
    const savedView = await saveBotFallbacks(http, loaded.draft, { move: { from: 1, to: 0 } }, loaded)
    assert.equal(state.writes[0].path, definitionPath)
    assert.deepEqual(state.writes[0].body.modelSettings.fallbacks.map((item) => item.model), ['second-fallback', 'first-fallback'])
    assert.equal(state.writes[0].body.modelSettings.useSpaceFallbacks, false)
    assert.equal(state.writes[0].body.modelSettings.temperature, 0.7)
    assert.equal(state.writes[0].body.modelSettings.maxOutputTokens, 4096)
    assert.equal(state.writes[0].body.memorySettings, null)
    assert.equal(state.writes[0].body.sandboxSettings, null)
    assert.equal(state.writes[0].body.runLimits, null)
    assert.equal(savedView.projection.rows[0].model, 'second-fallback')
    const inherited = await saveBotFallbacks(http, savedView.draft, { inheritSpace: true }, savedView)
    assert.deepEqual(state.writes[1].body.modelSettings.fallbacks, [])
    assert.equal(state.writes[1].body.modelSettings.useSpaceFallbacks, true)
    assert.equal(inherited.projection.inheritsSpace, true)
    assert.equal(inherited.chain.models[1].model, 'space-fallback')
})

test('space fallback save replaces the space list and a stale list is refused', async () => {
    const state = { bot: detail(), space: spaceList.map((item) => ({ ...item })), writes: [] }
    const http = fallbackHttp(state)
    const loaded = await loadSpaceFallbackList(http)
    assert.equal(loaded.scope, 'space')
    const savedView = await saveSpaceFallbacks(http, loaded.saved, {
        add: { connectionId: ids.fallbackA, model: 'first-fallback' },
    })
    assert.equal(state.writes[0].path, spaceFallbacksPath)
    assert.deepEqual(state.writes[0].body, {
        fallbacks: [...spaceList, { connectionId: ids.fallbackA, model: 'first-fallback' }],
    })
    assert.equal(savedView.fallbacks.length, 2)
    state.space = [{ connectionId: ids.fallbackB, model: 'second-fallback' }]
    await assert.rejects(
        saveSpaceFallbacks(http, loaded.saved, { add: { connectionId: ids.fallbackB, model: 'third-fallback' } }),
        StaleFallbacks,
    )
})

test('a stale bot modelSettings save is refused and a missing space never leaves the tenant', async () => {
    const http = client(async ({ method, path }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET' && path === definitionPath) {
            return {
                status: 200,
                value: detail({
                    modelSettings: { ...detail().modelSettings, temperature: 0.1 },
                }),
            }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(
        saveBotFallbacks(
            http,
            draftFrom(saved()),
            { fallbacks: [{ connectionId: ids.fallbackA, model: 'third-fallback' }] },
            { spaceFallbacks: spaceList },
        ),
        (error) => error instanceof StaleDefinition && error.fields.includes('modelSettings'),
    )
    const bare = { spaceId: '', request: async () => ({ status: 200, value: {} }) }
    await assert.rejects(loadBotModelChain(bare, ids.bot), /Choose a space first/)
    await assert.rejects(handleBotModelFallbacks(http, 'saveBotFallbacks', { bot: ids.other, saved: detail() }), /another bot/)
    const otherId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
    const otherSpace = client(async ({ method, path }) => {
        if (method === 'GET' && path === `/api/spaces/${otherId}/model-fallbacks`) return { status: 200, value: { fallbacks: spaceList } }
        if (method === 'GET' && path === `/api/spaces/${otherId}/model-connections`) return { status: 200, value: connections() }
        if (method === 'GET' && path === `/api/spaces/${otherId}/models`) return { status: 200, value: spaceModels() }
        throw new Error(`unexpected ${method} ${path}`)
    }, otherId)
    const loaded = await loadSpaceFallbackList(otherSpace)
    assert.equal(otherSpace.calls[0].path, `/api/spaces/${otherId}/model-fallbacks`)
    assert.equal(loaded.scope, 'space')
    assert.equal(otherSpace.calls.every((call) => call.path.startsWith(`/api/spaces/${otherId}/`)), true)
})

test('fallback actions are registered and a 400 keeps the server sentence', async () => {
    for (const action of botModelFallbackActions) assert.ok(implementedActions.includes(action))
    const request = createApiTransport({
        mode: 'browser',
        fetch: async () => {
            throw new Error('network')
        },
    })
    await assert.rejects(request('unknownFallbackAction', { account: 'ada@example.com', space: ids.space }), /no HTTP mapping/)
    const http = client(async ({ method, path }) => {
        if (method === 'GET' && path === spaceFallbacksPath) return { status: 200, value: { fallbacks: [] } }
        if (method === 'PUT' && path === spaceFallbacksPath) {
            return { status: 400, value: { title: "The model missing-model is not in that connection's catalog." } }
        }
        if (method === 'GET' && (path === connectionsPath || path === modelsPath)) return { status: 200, value: path === modelsPath ? { models: [], unavailable: [] } : [] }
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(
        saveSpaceFallbacks(http, [], { fallbacks: [{ connectionId: ids.connection, model: 'missing-model' }] }),
        (error) => error instanceof ApiError && error.message.endsWith('.'),
    )
    const body = updateRequest(saved(), { modelSettings: { fallbacks: [own[1], own[0]], useSpaceFallbacks: false } })
    assert.deepEqual(body.modelSettings.fallbacks, [own[1], own[0]])
    assert.equal(body.modelSettings.temperature, 0.7)
})

test('the editor checks the draft primary and keeps chain labels when choices fail', () => {
    const bot = saved()
    const context = { chain: chain([{ ...own[0], displayName: 'First fallback' }]) }
    const draft = previewDefinition(bot, { modelConnectionId: own[0].connectionId, model: own[0].model })
    const view = projectBotFallbacks(draft, context, bot)
    assert.equal(view.problem, 'A fallback model cannot repeat the primary model.')
    assert.equal(view.rows[0].label, 'First fallback')
    assert.equal(view.rows[0].connectionName, 'Night')
    assert.equal(view.dirty, false)
    const removed = applyBotFallbackEdit(bot, {}, { remove: 0 })
    assert.equal(projectBotFallbacks(previewDefinition(draft, removed), context, bot).problem, null)
})

test('Crew saves the fallback order and other profile changes in a single definition write', async () => {
    const state = { bot: detail(), space: spaceList, writes: [] }
    const http = fallbackHttp(state)
    const bot = saved()
    const view = await handleBotModelFallbacks(http, 'botFallbacks', { bot: bot.id })
    const edit = applyBotFallbackEdit(bot, {}, { move: { from: 1, to: 0 } }, view.spaceFallbacks)
    await handleBotDefinition(http, 'updateBot', {
        bot: bot.id, saved: bot, ...edit, temperature: '0.4', reasoningEffort: 'high', instructions: 'Check moonrise.',
    })
    assert.equal(state.writes.length, 1)
    const [{ path, body }] = state.writes
    assert.equal(path, definitionPath)
    assert.deepEqual(body.modelSettings, {
        ...bot.modelSettings, fallbacks: [own[1], own[0]], temperature: 0.4, reasoningEffort: 'high',
    })
    assert.equal(body.instructions, 'Check moonrise.')
    assert.equal(body.sandboxSettings, null)
    assert.equal(body.memorySettings, null)
    assert.deepEqual(state.space, spaceList)
})

test('retrying a space save after an unconfirmed write accepts the matching order without writing twice', async () => {
    const state = { bot: detail(), space: spaceList, writes: [] }
    const http = fallbackHttp(state)
    const view = await handleBotModelFallbacks(http, 'spaceFallbacks')
    const args = { saved: view.saved, fallbacks: [] }
    await handleBotModelFallbacks(http, 'saveSpaceFallbacks', args)
    const retry = await handleBotModelFallbacks(http, 'saveSpaceFallbacks', args)
    assert.deepEqual(retry.saved, [])
    assert.equal(retry.projection.dirty, false)
    assert.deepEqual(state.writes.map(item => item.path), [spaceFallbacksPath])
})
