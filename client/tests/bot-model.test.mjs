import { handleBotEditor } from '../src/botEditorHandlers.ts'
import { tuneModel, callEdits } from '../src/editorDraft.ts'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { DefinitionProblem, StaleDefinition, draftFrom, editsFromAction, planSave, previewDefinition, readBotDetail, updateRequest } from '../src/botDefinition.ts'
import { handleBotDefinition, saveBotDefinition } from '../src/botDefinitionHandlers.ts'
import {
    applyKnownCapabilities,
    applyModelChoice,
    capabilityProblem,
    followsSpaceModel,
    imageReaderInactive,
    imageReaderNeeded,
    imageReaderProblem,
    imageReaderUnavailable,
    imageReaderUnavailableEmpty,
    imageReaderUnknown,
    imageReadersNotKnown,
    keepWhatModelSupports,
    modelEditsFrom,
    modelSaveProblem,
    noImageReaders,
    projectModel,
    readCatalogModels,
    readSpaceModels,
    readerChoices,
} from '../src/botModel.ts'
import { loadBotModel, saveBotModel } from '../src/botModelHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    eyes: '33333333-3333-4333-8333-333333333333',
    fallbackA: '44444444-4444-4444-8444-444444444444',
    fallbackB: '55555555-5555-4555-8555-555555555555',
    space: '99999999-9999-4999-8999-999999999999',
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
            webSearch: 'automatic',
            structuredOutput: true,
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
            desktop: true,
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

function catalogEntry(model, extras = {}) {
    return {
        model,
        displayName: extras.displayName ?? model,
        capabilities: {
            contextSize: 128000,
            maxOutputSize: 8192,
            toolCalling: true,
            streaming: true,
            vision: false,
            reasoning: true,
            reasoningEfforts: ['low', 'high'],
            structuredOutput: true,
            webSearch: true,
            ...(extras.capabilities ?? {}),
        },
        traits: extras.traits ?? [],
        state: extras.state ?? 'available',
        lastSeenAt: '2026-12-18T18:00:00.000Z',
    }
}

function connection(id, name, extras = {}) {
    return {
        id,
        name,
        kind: 'openai',
        status: 'ready',
        hasKey: true,
        defaultModel: extras.defaultModel ?? 'night-planner',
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
        desktopAllowed: true,
    }
}

function saved(overrides) {
    return readBotDetail(detail(overrides))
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

const definitionPath = `/api/spaces/${ids.space}/bots/${ids.bot}/definition`
const defaultsPath = `/api/spaces/${ids.space}/bot-defaults`
const connectionsPath = `/api/spaces/${ids.space}/model-connections`
const catalogPath = `/api/spaces/${ids.space}/model-connections/${ids.connection}/models`
const eyesPath = `/api/spaces/${ids.space}/model-connections/${ids.eyes}/models`
const spaceModelsPath = `/api/spaces/${ids.space}/models`

test('projection shows shared fields for an unknown model and hides unsupported capabilities', () => {
    const bot = saved()
    const known = projectModel(bot, {
        catalog: readCatalogModels([catalogEntry('night-planner')]),
        spaceDefault: { modelConnectionId: ids.connection, model: 'night-planner', sandboxDesktop: true, sandboxChangeable: true },
    })
    assert.equal(known.followsSpaceDefault, true)
    assert.equal(known.unknownModel, false)
    assert.equal(known.temperature.shown, true)
    assert.equal(known.temperature.inherited, false)
    assert.equal(known.maxOutputTokens.hint, 'This model writes at most 8192.')
    assert.equal(known.reasoningEffort.shown, true)
    assert.deepEqual(
        known.reasoningEffort.options.map((item) => item.value),
        ['', 'low', 'high'],
    )
    assert.equal(known.webSearch.shown, true)
    assert.equal(known.structuredOutput.shown, true)

    const plain = projectModel(bot, {
        catalog: readCatalogModels([
            catalogEntry('night-planner', {
                capabilities: { reasoningEfforts: [], webSearch: false, structuredOutput: false, vision: true },
            }),
        ]),
    })
    assert.equal(plain.reasoningEffort.shown, false)
    assert.equal(plain.webSearch.shown, false)
    assert.equal(plain.structuredOutput.shown, false)
    assert.equal(plain.temperature.shown, true)
    assert.equal(plain.maxOutputTokens.shown, true)

    const unknown = projectModel(saved({ model: 'typed-by-hand' }), {
        catalog: readCatalogModels([catalogEntry('night-planner')]),
    })
    assert.equal(unknown.unknownModel, true)
    assert.match(unknown.unknownNotice, /does not know this model's capabilities/)
    assert.equal(unknown.temperature.shown, true)
    assert.equal(unknown.maxOutputTokens.shown, true)
    assert.equal(unknown.reasoningEffort.shown, false)
    assert.equal(unknown.webSearch.shown, false)
    assert.equal(unknown.structuredOutput.shown, false)
    assert.equal(unknown.screenReader.shown, true)
})

test('explicit clears return temperature, tokens, effort, search, JSON answers, and the screen reader to their defaults', () => {
    const bot = saved({
        sandboxSettings: {
            ...detail().sandboxSettings,
            screenReader: { modelConnectionId: ids.eyes, model: 'sample-eyes' },
        },
    })
    const edits = modelEditsFrom({
        temperature: '',
        maxOutputTokens: null,
        reasoningEffort: '',
        webSearch: null,
        structuredOutput: false,
        screenReader: '',
    })
    const preview = previewDefinition(bot, edits)
    assert.equal(preview.modelSettings.temperature, null)
    assert.equal(preview.modelSettings.maxOutputTokens, null)
    assert.equal(preview.modelSettings.reasoningEffort, null)
    assert.equal(preview.modelSettings.webSearch, 'off')
    assert.equal(preview.modelSettings.structuredOutput, false)
    assert.equal(preview.sandboxSettings.screenReader, null)
    assert.equal(preview.sandboxSettings.size, 'standard')
    assert.equal(preview.sandboxSettings.memoryMb, 2048)
    assert.deepEqual(preview.modelSettings.fallbacks, chain)
    const body = updateRequest(bot, edits)
    assert.equal(body.modelSettings.temperature, null)
    assert.equal(body.modelSettings.maxOutputTokens, null)
    assert.equal(body.modelSettings.reasoningEffort, null)
    assert.equal(body.modelSettings.webSearch, 'off')
    assert.equal(body.sandboxSettings.screenReader, null)
    assert.equal(body.sandboxSettings.desktop, true)
    assert.equal(body.memorySettings, null)
})

test('switching to a model without reasoning, search, or JSON clears those draft values and keeps unknown models intact', () => {
    const bot = saved()
    const limited = readCatalogModels([
        catalogEntry('plain-writer', {
            capabilities: { reasoningEfforts: [], webSearch: false, structuredOutput: false, vision: true, maxOutputSize: 2048 },
        }),
    ])
    const switched = applyModelChoice(bot, {}, { model: 'plain-writer', catalog: limited })
    const preview = previewDefinition(bot, switched)
    assert.equal(preview.model, 'plain-writer')
    assert.equal(preview.modelSettings.reasoningEffort, null)
    assert.equal(preview.modelSettings.webSearch, 'off')
    assert.equal(preview.modelSettings.structuredOutput, false)
    assert.equal(preview.modelSettings.temperature, 0.7)
    assert.equal(preview.modelSettings.maxOutputTokens, 4096)
    assert.deepEqual(preview.modelSettings.fallbacks, chain)
    assert.equal(
        capabilityProblem(preview.modelSettings, limited[0].capabilities, 'plain-writer'),
        'plain-writer writes at most 2048 tokens in one answer.',
    )

    const unknown = applyKnownCapabilities(bot, { model: 'typed-by-hand' }, limited)
    const kept = previewDefinition(bot, unknown)
    assert.equal(kept.modelSettings.reasoningEffort, 'low')
    assert.equal(kept.modelSettings.webSearch, 'automatic')
    assert.equal(kept.modelSettings.structuredOutput, true)
    assert.equal(keepWhatModelSupports(bot.modelSettings, null).reasoningEffort, 'low')
})

test('a non-vision model with a screen offers vision-only readers and inherited space model defaults stay comparable', () => {
    const connections = [connection(ids.connection, 'Night'), connection(ids.eyes, 'Eyes', { defaultModel: 'sample-eyes' })]
    const catalogs = {
        [ids.connection]: readCatalogModels([
            catalogEntry('night-planner', { capabilities: { vision: false } }),
            catalogEntry('voice-only', { traits: ['voice-only'], capabilities: { vision: true } }),
        ]),
        [ids.eyes]: readCatalogModels([
            catalogEntry('sample-eyes', { displayName: 'Sample eyes', capabilities: { vision: true } }),
            catalogEntry('blind-helper', { capabilities: { vision: false } }),
        ]),
    }
    const readers = readerChoices(connections, catalogs)
    assert.deepEqual(
        readers.map((item) => item.model),
        ['sample-eyes'],
    )
    const projection = projectModel(saved(), { catalog: catalogs[ids.connection], readers })
    assert.equal(projection.screenReader.shown, true)
    assert.equal(projection.screenReader.needsScreen, false)
    assert.equal(projection.screenReader.options[0].label, 'Its own model (cannot read images)')
    assert.equal(projection.screenReader.options[1].label, 'Sample eyes')
    assert.equal(followsSpaceModel(saved(), { modelConnectionId: ids.connection, model: 'other', sandboxDesktop: true, sandboxChangeable: true }), false)
    const space = modelEditsFrom(
        { useSpaceDefault: true },
        { modelConnectionId: ids.connection, model: 'night-planner', sandboxDesktop: true, sandboxChangeable: true },
    )
    assert.equal(space.model, 'night-planner')
    assert.equal(space.modelConnectionId, ids.connection)
})

test('load and save model capabilities through the shared definition transport', async () => {
    let current = detail()
    const writes = []
    const http = client(async ({ method, path, body }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults({ sandboxDesktop: true }) }
        if (method === 'GET' && path === connectionsPath) {
            return { status: 200, value: [connection(ids.connection, 'Night'), connection(ids.eyes, 'Eyes', { defaultModel: 'sample-eyes' })] }
        }
        if (method === 'GET' && path === catalogPath) {
            return { status: 200, value: [catalogEntry('night-planner'), catalogEntry('plain-writer', { capabilities: { reasoningEfforts: [], webSearch: false, structuredOutput: false } })] }
        }
        if (method === 'GET' && path === eyesPath) {
            return { status: 200, value: [catalogEntry('sample-eyes', { displayName: 'Sample eyes', capabilities: { vision: true } })] }
        }
        if (method === 'GET' && path === spaceModelsPath) {
            return {
                status: 200,
                value: {
                    models: [{ connectionId: ids.connection, model: 'night-planner', name: 'Night planner', favorite: true, reasoningEfforts: ['low', 'high'], webSearch: true }],
                    unavailable: [],
                },
            }
        }
        if (method === 'GET' && path === definitionPath) return { status: 200, value: current }
        if (method === 'PUT' && path === definitionPath) {
            writes.push(body)
            current = {
                ...current,
                model: body.model ?? current.model,
                modelSettings: body.modelSettings ?? current.modelSettings,
                sandboxSettings: body.sandboxSettings ?? current.sandboxSettings,
            }
            return { status: 200, value: current }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })

    const loaded = await loadBotModel(http, ids.bot)
    assert.equal(loaded.projection.reasoningEffort.shown, true)
    assert.equal(loaded.spaceModels.models[0].favorite, true)
    assert.equal(loaded.readers[0].model, 'sample-eyes')
    assert.equal(loaded.draft.saved.modelSettings.useSpaceFallbacks, false)

    const cleared = await saveBotModel(http, loaded.draft, { temperature: '', reasoningEffort: '', webSearch: 'off' }, loaded)
    assert.equal(writes[0].modelSettings.temperature, null)
    assert.equal(writes[0].modelSettings.reasoningEffort, null)
    assert.equal(writes[0].modelSettings.webSearch, 'off')
    assert.deepEqual(writes[0].modelSettings.fallbacks, chain)
    assert.equal(writes[0].modelSettings.useSpaceFallbacks, false)
    assert.equal(writes[0].sandboxSettings, null)
    assert.equal(writes[0].memorySettings, null)
    assert.equal(cleared.projection.temperature.inherited, true)
    assert.equal(cleared.draft.saved.modelSettings.maxOutputTokens, 4096)

    const viewed = await handleBotDefinition(http, 'definition', { bot: ids.bot })
    const updated = await handleBotDefinition(http, 'updateBot', {
        bot: ids.bot,
        saved: viewed.saved,
        catalog: [catalogEntry('night-planner')],
        structuredOutput: false,
        screenReader: { modelConnectionId: ids.eyes, model: 'sample-eyes' },
        readers: loaded.readers,
    })
    assert.equal(updated.structuredOutput, false)
    assert.equal(updated.screenReader.model, 'sample-eyes')
    assert.equal(writes[1].sandboxSettings.size, 'standard')
    assert.equal(writes[1].sandboxSettings.memoryMb, 2048)
    assert.equal(writes[1].sandboxSettings.desktop, true)
    assert.deepEqual(writes[1].modelSettings.fallbacks, chain)
    assert.equal(readSpaceModels({ models: [], unavailable: [] }).models.length, 0)
})

test('a stale model field is refused and a locked desktop refuses a new screen reader', async () => {
    const bot = saved()
    const staleHttp = client(async ({ method, path }) => {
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
        saveBotDefinition(staleHttp, { ...draftFrom(bot), edits: { modelSettings: { reasoningEffort: 'high' } } }),
        (error) => error instanceof StaleDefinition && error.fields.includes('modelSettings'),
    )
    assert.deepEqual(staleHttp.calls.map((call) => call.method), ['GET'])

    const locked = {
        memoryChangeable: true,
        memoryEnabled: false,
        sandboxChangeable: false,
        sandboxPolicy: 'private',
        sandboxNetwork: 'off',
        sandboxDesktop: false,
        limitsChangeable: true,
    }
    const http = client(async ({ method, path }) => {
        if (method === 'GET' && path === definitionPath) return { status: 200, value: detail() }
        throw new Error('definition must not be written')
    })
    await assert.rejects(
        saveBotModel(
            http,
            { ...draftFrom(saved({ sandboxSettings: { ...detail().sandboxSettings, desktop: false } }), locked), edits: {} },
            { screenReader: { modelConnectionId: ids.eyes, model: 'sample-eyes' } },
            {
                catalog: readCatalogModels([catalogEntry('night-planner')]),
                readers: [
                    {
                        connectionId: ids.eyes,
                        connectionName: 'Eyes',
                        model: 'sample-eyes',
                        displayName: 'Sample eyes',
                        value: `${ids.eyes}/sample-eyes`,
                    },
                ],
                locks: locked,
            },
        ),
        (error) => error instanceof DefinitionProblem && /without a screen/.test(error.message),
    )
})

test('registered definition save keeps capability edits on the existing actions and preserves unedited fields', async () => {
    for (const action of ['definition', 'updateBot', 'makeBot']) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let current = detail()
    const writes = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => crypto.randomUUID(),
        fetch: async (url, init) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: scope.account,
                    displayName: 'Owner',
                    spaces: [{ id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' }],
                })
            }
            if (path === `/api/spaces/${ids.space}/bot-defaults`) return Response.json(defaults({ sandboxDesktop: true }))
            assert.equal(path, definitionPath)
            if (init.method === 'PUT') {
                const body = JSON.parse(init.body)
                writes.push(body)
                current = {
                    ...current,
                    modelSettings: body.modelSettings ?? current.modelSettings,
                    sandboxSettings: body.sandboxSettings ?? current.sandboxSettings,
                    instructions: body.instructions ?? current.instructions,
                }
            }
            return Response.json(current)
        },
    })
    await request('login', { address: 'https://example.com', email: scope.account, password: crypto.randomUUID() })
    const { saved } = await request('definition', scope)
    const updated = await request('updateBot', {
        ...scope,
        saved,
        catalog: [catalogEntry('night-planner')],
        reasoningEffort: 'high',
        webSearch: 'on',
        structuredOutput: true,
        limits: { temperature: '0,5', maxOutputTokens: '' },
    })
    assert.equal(updated.reasoningEffort, 'high')
    assert.equal(updated.webSearch, 'on')
    assert.equal(updated.temperature, 0.5)
    assert.equal(updated.maxOutputTokens, null)
    assert.deepEqual(updated.modelSettings.fallbacks, chain)
    assert.equal(writes[0].memorySettings, null)
    assert.equal(writes[0].sandboxSettings, null)
    assert.equal(writes[0].runLimits, null)
    const kept = await request('updateBot', { ...scope, saved: updated.saved, instructions: 'Look twice.' })
    assert.equal(kept.instructions, 'Look twice.')
    assert.equal(writes[1].modelSettings, null)
    assert.equal(kept.modelSettings.reasoningEffort, 'high')
    assert.deepEqual(kept.modelSettings.fallbacks, chain)
})

test('Crew reads model defaults and cross-connection readers without replacing its draft', async () => {
    const rows = {
        [connectionsPath]: [connection(ids.connection, 'Text'), connection(ids.eyes, 'Images')],
        [catalogPath]: [catalogEntry('night-planner')],
        [eyesPath]: [catalogEntry('vision', { capabilities: { vision: true } })],
        [defaultsPath]: defaults(),
    }
    const http = client(({ path }) => ({ status: 200, value: rows[path] }))
    const options = await handleBotEditor(http, 'modelOptions', { connection: ids.connection })
    assert.equal(options.readers[0].connectionId, ids.eyes)
    assert.equal(options.spaceDefault.model, 'night-planner')
    assert.equal(options.catalog[0].capabilities.maxOutputSize, 8192)
    assert.deepEqual(http.calls.map(call => call.path).sort(), Object.keys(rows).sort())
    assert.ok(http.calls.every(call => call.method === 'GET'))
})

test('combined Crew draft preserves fallbacks, clears unsupported options and guards both face IDs', () => {
    const initial = saved()
    const context = { catalog: [catalogEntry('other', {
        capabilities: { reasoningEfforts: [], webSearch: false, structuredOutput: false },
    })] }
    const tuning = { reasoningEffort: 'high', webSearch: 'on', structuredOutput: true }
    const next = tuneModel(initial, ids.connection, 'other', tuning, context)
    assert.equal(next.reset, true)
    const calls = callEdits(initial, { speak: null, live: { connectionId: ids.connection, model: 'call', voice: 'River' } },
        { provider: 'simli', id: ids.eyes })
    const merged = editsFromAction({ model: 'other', ...next.edits, ...calls.edits })
    const after = previewDefinition(initial, merged)
    assert.deepEqual(after.modelSettings.fallbacks, initial.modelSettings.fallbacks)
    assert.equal(after.modelSettings.reasoningEffort, null)
    assert.equal(after.modelSettings.webSearch, 'off')
    assert.equal(after.modelSettings.structuredOutput, false)
    assert.equal(after.voice.live.voice, 'River')
    assert.equal(after.simliFaceId, ids.eyes)
    assert.deepEqual(planSave(initial, saved({ talkingAvatarId: 'sample' }), merged), {
        ok: false, fields: ['talkingAvatarId'],
    })
    assert.deepEqual(callEdits(after, after.voice).edits, {})
})

test('a text-only bot can save and clear its chat image reader independently of the desktop', () => {
    const bot = saved()
    const imageReader = { connectionId: ids.eyes, model: 'sample/eyes' }
    const context = {
        catalog: readCatalogModels([catalogEntry(bot.model, { capabilities: { vision: false } })]),
        readers: readerChoices([connection(ids.eyes, 'Eyes')], {
            [ids.eyes]: readCatalogModels([catalogEntry(imageReader.model, { capabilities: { vision: true } })]),
        }),
    }
    const tune = (initial, reader) => tuneModel(initial, ids.connection, bot.model, { imageReader: reader }, context, false)
    const empty = projectModel(bot, context)
    assert.equal(empty.imageReader.options[0].value, '')
    assert.equal(empty.imageReader.options[0].label, 'Off')
    assert.equal(empty.imageReader.valueKey, '')
    assert.equal(empty.imageReader.options.some((option) => option.value === ids.eyes + '/sample/eyes'), true)
    const draft = tune(bot, imageReader)
    assert.equal(draft.projection.imageReader.shown, true)
    assert.equal(draft.projection.imageReader.valueKey, ids.eyes + '/sample/eyes')
    const body = updateRequest(bot, editsFromAction(draft.edits))
    assert.deepEqual(body.modelSettings.imageReader, imageReader)
    assert.equal(body.sandboxSettings, null)
    const loaded = saved({ modelSettings: body.modelSettings })
    assert.deepEqual(updateRequest(loaded, { modelSettings: { temperature: 0.5 } }).modelSettings.imageReader, imageReader)
    assert.equal(updateRequest(loaded, editsFromAction(tune(loaded, null).edits)).modelSettings.imageReader, null)
    const screen = { modelConnectionId: ids.eyes, model: 'sample/eyes' }
    const withScreen = saved({ sandboxSettings: { ...saved().sandboxSettings, screenReader: screen } })
    const keptScreen = tuneModel(withScreen, ids.connection, bot.model, { imageReader }, context, true)
    assert.equal(updateRequest(withScreen, editsFromAction(keptScreen.edits)).sandboxSettings, null)
    assert.deepEqual(
        previewDefinition(withScreen, editsFromAction(keptScreen.edits)).sandboxSettings.screenReader,
        screen,
    )
    assert.equal(draft.projection.imageReader.hint, `Each new chat picture goes to sample/eyes for a description. The selected provider receives the picture and may charge for it. The conversation stays with this bot’s model.`)
    assert.equal(tune(bot, null).projection.imageReader.hint, imageReaderNeeded)
})

test('chat image reader stays visible and inactive when the primary model already reads pictures', () => {
    const imageReader = { connectionId: ids.eyes, model: 'sample/eyes' }
    const readers = readerChoices([connection(ids.eyes, 'Eyes')], {
        [ids.eyes]: readCatalogModels([catalogEntry(imageReader.model, { capabilities: { vision: true } })]),
    })
    const seeing = saved({
        modelSettings: { ...saved().modelSettings, imageReader },
    })
    const hidden = projectModel(saved(), {
        catalog: readCatalogModels([catalogEntry('night-planner', { capabilities: { vision: true } })]),
        readers,
    })
    assert.equal(hidden.imageReader.shown, false)
    const kept = projectModel(seeing, {
        catalog: readCatalogModels([catalogEntry('night-planner', { capabilities: { vision: true } })]),
        readers,
    })
    assert.equal(kept.imageReader.shown, true)
    assert.equal(kept.imageReader.inactive, true)
    assert.equal(kept.imageReader.hint, imageReaderInactive)
    assert.equal(kept.imageReader.valueKey, ids.eyes + '/sample/eyes')
})

test('chat image reader names a missing saved model, an empty catalog, and a failed load', () => {
    const imageReader = { connectionId: ids.eyes, model: 'gone-eyes' }
    const bot = saved({ modelSettings: { ...saved().modelSettings, imageReader } })
    const catalog = readCatalogModels([catalogEntry(bot.model, { capabilities: { vision: false } })])
    const missing = projectModel(bot, { catalog, readers: [] })
    assert.equal(missing.imageReader.unavailable, true)
    assert.equal(missing.imageReader.noReaders, true)
    assert.equal(missing.imageReader.hint, imageReaderUnavailableEmpty)
    assert.equal(missing.imageReader.options[1].label, 'gone-eyes')
    assert.match(imageReaderProblem(imageReader, []) ?? '', /gone-eyes/)
    assert.match(modelSaveProblem(bot, { modelSettings: { imageReader } }, { catalog, readers: [] }) ?? '', /gone-eyes/)
    assert.equal(modelSaveProblem(bot, { modelSettings: { imageReader: null } }, { catalog, readers: [] }), null)
    const listed = readerChoices([connection(ids.eyes, 'Eyes')], {
        [ids.eyes]: readCatalogModels([catalogEntry('sample/eyes', { capabilities: { vision: true } })]),
    })
    const gone = projectModel(bot, { catalog, readers: listed })
    assert.equal(gone.imageReader.unavailable, true)
    assert.equal(gone.imageReader.noReaders, false)
    assert.equal(gone.imageReader.hint, imageReaderUnavailable)
    const empty = projectModel(saved(), { catalog, readers: [] })
    assert.equal(empty.imageReader.noReaders, true)
    assert.equal(empty.imageReader.hint, noImageReaders)
    const failed = projectModel(bot, { catalog, readers: null })
    assert.equal(failed.imageReader.readersKnown, false)
    assert.equal(failed.imageReader.hint, imageReadersNotKnown)
    assert.equal(failed.imageReader.valueKey, ids.eyes + '/gone-eyes')
    const unknown = projectModel(saved({ model: 'typed-elsewhere' }), {
        catalog,
        readers: readerChoices([connection(ids.eyes, 'Eyes')], {
            [ids.eyes]: readCatalogModels([catalogEntry('sample/eyes', { capabilities: { vision: true } })]),
        }),
    })
    assert.equal(unknown.unknownModel, true)
    assert.equal(unknown.imageReader.shown, true)
    assert.equal(unknown.imageReader.hint, imageReaderUnknown)
})
