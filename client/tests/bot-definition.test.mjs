import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    DefinitionProblem,
    StaleDefinition,
    createBotRequest,
    draftFrom,
    editsFromAction,
    fingerprint,
    followsHandle,
    planSave,
    previewDefinition,
    readBotDetail,
    requestIdPolicy,
    stem,
    toCrewDefinition,
    updateRequest,
    validateDefinition,
} from '../src/botDefinition.ts'
import {
    CreateBotError,
    botDefinitionActions,

    createBot,
    handleBotDefinition,
    loadBotDefinition,
    saveBotDefinition,
} from '../src/botDefinitionHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    fallbackA: '33333333-3333-4333-8333-333333333333',
    fallbackB: '44444444-4444-4444-8444-444444444444',
    face: '55555555-5555-4555-8555-555555555555',
    sheet: '66666666-6666-4666-8666-666666666666',
    request: '88888888-8888-4888-8888-888888888888',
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
        avatar: { emoji: null, fileId: null, sheetFileId: ids.sheet, sheet: null, liveFace: false },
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
        simliFaceId: ids.face,
        talkingAvatarId: null,
        ...overrides,
    }
}

function saved(overrides) {
    return readBotDetail(detail(overrides))
}

function locks(overrides = {}) {
    return {
        memoryChangeable: true,
        memoryEnabled: false,
        sandboxChangeable: true,
        sandboxPolicy: 'none',
        sandboxNetwork: 'off',
        sandboxDesktop: false,
        limitsChangeable: true,
        ...overrides,
    }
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
const collectionPath = `/api/spaces/${ids.space}/bots`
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

test('a name keeps the handle it made, including a numbered and a legacy stem', () => {
    assert.equal(stem('New bot'), 'new-bot')
    assert.equal(stem('A  B'), 'a-b')
    assert.equal(followsHandle('new-bot-2', 'New bot'), true)
    assert.equal(followsHandle('new-bot-1', 'New bot'), false)
    assert.equal(followsHandle('a--b', 'A  B'), true)
    assert.equal(followsHandle('', 'Scout'), true)
})

test('an instructions edit leaves fallbacks, notes, sandbox size, and judged checks stored', () => {
    const bot = saved()
    const body = updateRequest(bot, { instructions: 'Look twice.' })
    assert.equal(body.instructions, 'Look twice.')
    assert.equal(body.modelSettings, null)
    assert.equal(body.memorySettings, null)
    assert.equal(body.sandboxSettings, null)
    assert.equal(body.runLimits, null)
    assert.equal(body.avatar, null)
    assert.equal(body.simliFaceId, null)
    assert.equal(body.talkingAvatarId, null)
    assert.equal(body.handleFollowsName, null)
    for (const key of ['name', 'handle', 'avatar', 'descriptionForBots', 'modelConnectionId', 'model', 'buildLimits']) {
        assert.equal(body[key], null)
    }
})

test('a visible model edit keeps fallback order and a disabled space chain', () => {
    const bot = saved()
    const body = updateRequest(bot, { modelSettings: { temperature: 0 } })
    assert.equal(body.modelSettings.temperature, 0)
    assert.equal(body.modelSettings.useSpaceFallbacks, false)
    assert.deepEqual(body.modelSettings.fallbacks, chain)
    assert.equal(body.modelSettings.maxOutputTokens, 4096)
    assert.equal(body.modelSettings.reasoningEffort, 'low')
    assert.equal(body.instructions, null)
})

test('inherited and empty fallback chains round-trip when a model parameter changes', () => {
    const inherited = saved()
    inherited.modelSettings = { ...inherited.modelSettings, fallbacks: [], useSpaceFallbacks: true }
    const body = updateRequest(inherited, { modelSettings: { maxOutputTokens: null } })
    assert.deepEqual(body.modelSettings.fallbacks, [])
    assert.equal(body.modelSettings.useSpaceFallbacks, true)
    assert.equal(body.modelSettings.maxOutputTokens, null)
    assert.equal(body.modelSettings.temperature, 0.7)
})

test('an explicit clear removes that value and still sends the rest of the object', () => {
    const bot = saved()
    bot.talkingAvatarId = 'ava4'
    const cleared = updateRequest(bot, {
        descriptionForBots: '',
        modelSettings: { temperature: null, fallbacks: [] },
        simliFaceId: '',
        talkingAvatarId: '',
    })
    assert.equal(cleared.descriptionForBots, '')
    assert.equal(cleared.modelSettings.temperature, null)
    assert.deepEqual(cleared.modelSettings.fallbacks, [])
    assert.equal(cleared.modelSettings.useSpaceFallbacks, false)
    assert.equal(cleared.simliFaceId, '')
    assert.equal(cleared.talkingAvatarId, '')
    assert.equal(updateRequest(bot, { simliFaceId: null }).simliFaceId, null)
})

test('a partial nested edit keeps note limits, sandbox size, and the judged-check limit', () => {
    const bot = saved()
    const memory = updateRequest(bot, { memorySettings: { enabled: true } })
    assert.equal(memory.memorySettings.enabled, true)
    assert.equal(memory.memorySettings.maxNoteCharacters, 2000)
    assert.equal(memory.memorySettings.maxNotesCharacters, 20000)
    const sandbox = updateRequest(bot, { sandboxSettings: { desktop: true } })
    assert.equal(sandbox.sandboxSettings.desktop, true)
    assert.equal(sandbox.sandboxSettings.size, 'standard')
    assert.equal(sandbox.sandboxSettings.cpu, null)
    assert.equal(sandbox.sandboxSettings.memoryMb, 2048)
    const runs = updateRequest(bot, { runLimits: { maxSteps: 10 } })
    assert.equal(runs.runLimits.maxSteps, 10)
    assert.equal(runs.runLimits.maxJudgedChecks, 4)
    assert.equal(runs.runLimits.maxDelegations, 2)
})

test('renaming follows an unchosen handle and leaves a chosen handle where it is', () => {
    const bot = saved()
    const followed = updateRequest(bot, { name: 'Night Planner' })
    assert.equal(followed.name, 'Night Planner')
    assert.equal(followed.handle, 'night-planner')
    assert.equal(followed.handleFollowsName, true)
    const chosen = saved()
    chosen.handleChosen = true
    chosen.handle = 'lookout'
    const kept = updateRequest(chosen, { name: 'Night Planner' })
    assert.equal(kept.handle, null)
    assert.equal(kept.handleFollowsName, null)
    assert.equal(validateDefinition(chosen, { handleFollowsName: true }), 'A chosen handle no longer follows the name.')
})

test('a custom handle does not start following the name', () => {
    const bot = saved()
    bot.handle = 'lookout'
    const body = updateRequest(bot, { name: 'Night Planner' })
    assert.equal(body.handle, null)
    assert.equal(body.handleFollowsName, null)
    assert.equal(previewDefinition(bot, { name: 'Night Planner' }).handle, 'lookout')
})

test('an emoji edit sends the retired sheet that is already stored', () => {
    const bot = saved()
    const body = updateRequest(bot, { avatar: { emoji: '✦' } })
    assert.equal(body.avatar.emoji, '✦')
    assert.equal(body.avatar.sheetFileId, ids.sheet)
    assert.equal(body.avatar.fileId, null)
    assert.equal(validateDefinition(bot, { avatar: { sheetFileId: ids.connection } }), 'An animated look can no longer be replaced. Save leaves the current one in place.')
})

test('validation refuses a bad temperature, a long name, and an unreadable token without writing them', () => {
    const bot = saved()
    assert.equal(validateDefinition(bot, { modelSettings: { temperature: 2.1 } }), 'Enter a temperature from 0 to 2.')
    assert.equal(validateDefinition(bot, { modelSettings: { temperature: 'hot' } }), 'Enter a temperature from 0 to 2.')
    assert.equal(validateDefinition(bot, { modelSettings: { maxOutputTokens: '12.5' } }), 'Enter a whole number from 1 to 1,000,000 tokens.')
    assert.match(validateDefinition(bot, { name: ' ' }), /200/)
    assert.equal(validateDefinition(bot, { modelSettings: { temperature: 0 } }), null)
})

test('locks refuse a looser bot and still allow an edit that stays under them', () => {
    const memoryOff = locks({ memoryChangeable: false, memoryEnabled: false })
    const on = saved()
    on.memorySettings = { ...on.memorySettings, enabled: true }
    assert.match(validateDefinition(on, { instructions: 'Look twice.' }, memoryOff), /memory off/)
    assert.equal(validateDefinition(saved(), { instructions: 'Look twice.' }, memoryOff), null)
    const sandbox = locks({ sandboxChangeable: false, sandboxPolicy: 'none' })
    assert.match(validateDefinition(saved(), { instructions: 'Look twice.' }, sandbox), /without a sandbox/)
    const tight = saved()
    tight.sandboxPolicy = 'none'
    assert.equal(validateDefinition(tight, { sandboxSettings: { network: 'open' } }, sandbox), null)
    const capped = locks({ limitsChangeable: false, maxSteps: 20 })
    assert.match(validateDefinition(saved(), { runLimits: { maxSteps: 21 } }, capped), /model calls/)
    assert.equal(validateDefinition(saved(), { runLimits: { maxSteps: 20 } }, capped), null)
})

test('a stale edited field is refused and an unedited field that moved is left out', () => {
    const original = saved()
    const moved = saved()
    moved.instructions = 'Someone else wrote this.'
    moved.modelSettings = {
        ...moved.modelSettings,
        fallbacks: [{ connectionId: ids.fallbackB, model: 'replaced' }],
    }
    const conflict = planSave(original, moved, { instructions: 'Look twice.' })
    assert.equal(conflict.ok, false)
    assert.deepEqual(conflict.fields, ['instructions'])
    const kept = planSave(original, moved, { name: 'Night Planner' })
    assert.equal(kept.ok, true)
    assert.equal(kept.body.modelSettings, null)
    assert.equal(kept.body.instructions, null)
    assert.equal(kept.body.name, 'Night Planner')
    const sameChain = planSave(original, saved(), { modelSettings: { temperature: 0.2 } })
    assert.equal(sameChain.ok, true)
    assert.deepEqual(sameChain.body.modelSettings.fallbacks, chain)
})

test('integer and decimal strings from the contract read as numbers and default a missing chain to inheritance', () => {
    const wire = detail()
    wire.depth = '2'
    wire.modelSettings = { ...wire.modelSettings, temperature: '0.5', maxOutputTokens: '4096' }
    delete wire.modelSettings.useSpaceFallbacks
    delete wire.modelSettings.fallbacks
    wire.runLimits = { ...wire.runLimits, maxJudgedChecks: '4' }
    const bot = readBotDetail(wire)
    assert.equal(bot.depth, 2)
    assert.equal(bot.modelSettings.temperature, 0.5)
    assert.equal(bot.modelSettings.maxOutputTokens, 4096)
    assert.equal(bot.modelSettings.useSpaceFallbacks, true)
    assert.deepEqual(bot.modelSettings.fallbacks, [])
    assert.equal(bot.runLimits.maxJudgedChecks, 4)
    assert.throws(() => readBotDetail({ id: ids.bot }), DefinitionProblem)
})

test('Crew’s definition shape still carries the loaded document', () => {
    const bot = saved()
    const crew = toCrewDefinition(draftFrom(bot))
    assert.equal(crew.memoryEnabled, false)
    assert.equal(crew.temperature, 0.7)
    assert.equal(crew.followsName, true)
    assert.equal(crew.sheetFileId, ids.sheet)
    assert.equal(fingerprint(readBotDetail(crew)), fingerprint(bot))
    const patch = editsFromAction({
        description: '',
        approval: 'risky',
        limits: { temperature: '0,5' },
        symbol: '✦',
        connection: ids.fallbackA,
        model: 'other',
    })
    const body = updateRequest(bot, patch)
    assert.equal(body.descriptionForBots, '')
    assert.equal(body.approvalLevel, 'risky')
    assert.equal(body.modelSettings.temperature, 0.5)
    assert.deepEqual(body.modelSettings.fallbacks, chain)
    assert.equal(body.modelSettings.useSpaceFallbacks, false)
    assert.equal(body.avatar.emoji, '✦')
    assert.equal(body.avatar.sheetFileId, ids.sheet)
    assert.equal(body.modelConnectionId, ids.fallbackA)
    assert.equal(body.model, 'other')
})

test('request ids are reused after a dropped create and replaced after a refusal', () => {
    assert.equal(requestIdPolicy(0), 'reuse')
    assert.equal(requestIdPolicy(503), 'reuse')
    assert.equal(requestIdPolicy(400), 'replace')
    const body = createBotRequest({
        name: 'Scout',
        instructions: '',
        modelConnectionId: ids.connection,
        model: 'night-planner',
        requestId: ids.request,
    })
    assert.equal(body.instructions, '')
    assert.equal(body.requestId, ids.request)
    assert.equal(body.parentBotId, null)
    assert.throws(() => createBotRequest({ name: 'Scout', modelConnectionId: ids.connection, model: 'night-planner', requestId: 'not-a-uuid' }), /request id/)
})

test('save reloads the chain and does not put a stale or invalid draft', async () => {
    const bot = saved()
    const http = client(async ({ method, body }) => {
        if (method === 'GET') return { status: 200, value: detail() }
        assert.equal(body.instructions, 'Look twice.')
        assert.equal(body.modelSettings, null)
        return { status: 200, value: detail({ instructions: 'Look twice.' }) }
    })
    const reloaded = await saveBotDefinition(http, { ...draftFrom(bot), edits: { instructions: 'Look twice.' } })
    assert.equal(reloaded.saved.instructions, 'Look twice.')
    assert.deepEqual(reloaded.saved.modelSettings.fallbacks, chain)
    assert.equal(reloaded.saved.modelSettings.useSpaceFallbacks, false)
    assert.deepEqual(reloaded.edits, {})
    assert.deepEqual(http.calls.map((call) => call.method), ['GET', 'PUT'])

    const staleHttp = client(async () => ({ status: 200, value: detail({ instructions: 'Someone else wrote this.' }) }))
    await assert.rejects(
        saveBotDefinition(staleHttp, { ...draftFrom(bot), edits: { instructions: 'Look twice.' } }),
        (error) => error instanceof StaleDefinition && error.fields.includes('instructions'),
    )
    assert.deepEqual(staleHttp.calls.map((call) => call.method), ['GET'])

    const invalid = client(async () => ({ status: 200, value: detail() }))
    await assert.rejects(
        saveBotDefinition(invalid, { ...draftFrom(bot), edits: { modelSettings: { temperature: 9 } } }),
        DefinitionProblem,
    )
    assert.equal(invalid.calls.length, 0)
})

test('definition, update, and create speak the v1 paths and the Crew action names', async () => {
    const stored = detail()
    const http = client(async ({ method, path, body }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET' && path === definitionPath) return { status: 200, value: stored }
        if (method === 'PUT' && path === definitionPath) {
            assert.equal(body.modelSettings.temperature, 0.5)
            assert.deepEqual(body.modelSettings.fallbacks, chain)
            assert.equal(body.modelSettings.useSpaceFallbacks, false)
            return {
                status: 200,
                value: detail({
                    modelSettings: { ...stored.modelSettings, temperature: 0.5 },
                }),
            }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const loaded = await loadBotDefinition(http, ids.bot)
    assert.equal(loaded.saved.avatar.sheetFileId, ids.sheet)
    const viewed = await handleBotDefinition(http, 'definition', { bot: ids.bot })
    assert.equal(viewed.saved.modelSettings.useSpaceFallbacks, false)
    const updated = await handleBotDefinition(http, 'updateBot', {
        bot: ids.bot,
        saved: loaded.saved,
        limits: { temperature: '0,5' },
        previousName: 'Scout',
    })
    assert.equal(updated.temperature, 0.5)
    assert.deepEqual(updated.modelSettings.fallbacks, chain)

    const created = client(async ({ method, path, body }) => {
        if (method === 'POST' && path === collectionPath) {
            assert.equal(body.name, 'Scout')
            assert.equal(body.instructions, 'Be brief.')
            assert.equal(body.modelConnectionId, ids.connection)
            assert.equal(body.model, 'night-planner')
            assert.equal(body.parentBotId, null)
            assert.equal(body.requestId, ids.request)
            return {
                status: 201,
                value: {
                    id: ids.bot,
                    name: 'Scout',
                    handle: 'scout',
                    instructions: 'Be brief.',
                    modelConnectionId: ids.connection,
                    model: 'night-planner',
                    status: 'active',
                    parentBotId: null,
                },
            }
        }
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET') return { status: 200, value: stored }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const made = await handleBotDefinition(created, 'makeBot', {
        name: 'Scout',
        key: ids.request,
        instructions: 'Be brief.',
        connection: ids.connection,
        model: 'night-planner',
        parent: '',
    })
    assert.equal(made.summary.id, ids.bot)
    assert.equal(made.requestId, null)
    assert.deepEqual(made.definition.modelSettings.fallbacks, chain)
    assert.deepEqual(
        created.calls.map((call) => `${call.method} ${call.path}`),
        [`GET ${defaultsPath}`, `POST ${collectionPath}`, `GET ${definitionPath}`],
    )
})

test('a lost create keeps its request id and a refusal drops it', async () => {
    const lost = client(async () => {
        throw new ApiError(503, 'The server is still starting.')
    })
    await assert.rejects(createBot(lost, createInput()), (error) => {
        assert.equal(error instanceof CreateBotError, true)
        assert.equal(error.reuseRequestId, true)
        assert.equal(error.requestId, ids.request)
        assert.equal(error.botId, null)
        return true
    })
    const dropped = client(async () => {
        throw new Error('Couldn’t connect. Try again.')
    })
    await assert.rejects(createBot(dropped, createInput()), (error) => {
        assert.equal(error instanceof CreateBotError, true)
        assert.equal(error.status, 0)
        assert.equal(error.reuseRequestId, true)
        assert.equal(error.requestId, ids.request)
        return true
    })
    const refused = client(async () => ({ status: 400, value: { title: 'Choose a model for the bot.' } }))
    await assert.rejects(createBot(refused, createInput()), (error) => {
        assert.equal(error.reuseRequestId, false)
        assert.equal(error.requestId, null)
        assert.equal(error.status, 400)
        return true
    })
    let posts = 0
    const retry = client(async ({ method }) => {
        if (method === 'POST') {
            posts += 1
            if (posts === 1) throw new ApiError(503, 'The server is still starting.')
            return {
                status: 201,
                value: {
                    id: ids.bot,
                    name: 'Scout',
                    handle: 'scout',
                    instructions: '',
                    modelConnectionId: ids.connection,
                    model: 'night-planner',
                    status: 'active',
                    parentBotId: null,
                },
            }
        }
        return { status: 200, value: detail() }
    })
    await assert.rejects(createBot(retry, createInput()), (error) => error.reuseRequestId)
    const second = await createBot(retry, createInput())
    assert.equal(second.summary.id, ids.bot)
    assert.equal(posts, 2)
    assert.equal(retry.calls.filter((call) => call.method === 'POST')[1].body.requestId, ids.request)
})

test('a create that saved the bot and then failed the definition points at that bot', async () => {
    const http = client(async ({ method }) => {
        if (method === 'POST') {
            return {
                status: 201,
                value: {
                    id: ids.bot,
                    name: 'Scout',
                    handle: 'scout',
                    instructions: '',
                    modelConnectionId: ids.connection,
                    model: 'night-planner',
                    status: 'active',
                    parentBotId: null,
                },
            }
        }
        if (method === 'GET') return { status: 200, value: detail() }
        throw new Error('definition must not be written')
    })
    await assert.rejects(
        createBot(http, { ...createInput(), definition: { modelSettings: { temperature: 9 } } }),
        (error) => {
            assert.equal(error instanceof CreateBotError, true)
            assert.equal(error.botId, ids.bot)
            assert.equal(error.reuseRequestId, false)
            assert.equal(error.requestId, null)
            return true
        },
    )
    assert.deepEqual(http.calls.map((call) => call.method), ['POST', 'GET'])
})

test('a member refusal stays a 403 and a stale Crew name is not written', async () => {
    const denied = client(async () => {
        throw new ApiError(403, 'Owners and admins of this space change its bots.')
    })
    await assert.rejects(handleBotDefinition(denied, 'definition', { bot: ids.bot }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        return true
    })
    const http = client(async ({ path }) => {
        if (path === defaultsPath) return { status: 200, value: defaults() }
        return { status: 200, value: detail({ name: 'Renamed' }) }
    })
    await assert.rejects(
        handleBotDefinition(http, 'updateBot', {
            bot: ids.bot,
            name: 'Night Planner',
            previousName: 'Scout',
        }),
        StaleDefinition,
    )
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [`GET ${defaultsPath}`, `GET ${definitionPath}`],
    )
})

test('registered editor checks the original draft and preserves unrelated settings through HTTP', async () => {
    assert.deepEqual(botDefinitionActions, ['definition', 'updateBot', 'makeBot'])
    for (const action of botDefinitionActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    let current = detail()
    const writes = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => crypto.randomUUID(),
        fetch: async (url, init) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json({
                userId: 'owner', email: scope.account, displayName: 'Owner',
                spaces: [{ id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'owner' }],
            })
            if (path === `/api/spaces/${ids.space}/bot-defaults`) return Response.json(defaults())
            assert.equal(path, definitionPath)
            if (init.method === 'PUT') {
                const body = JSON.parse(init.body)
                writes.push(body)
                current = { ...current, instructions: body.instructions }
            }
            return Response.json(current)
        },
    })
    await request('login', { address: 'https://example.com', email: scope.account, password: crypto.randomUUID() })
    await assert.rejects(request('definition', { ...scope, space: 'outside' }), /another space/)
    const { saved } = await request('definition', scope)
    const updated = await request('updateBot', { ...scope, saved, instructions: 'New instructions' })
    assert.equal(updated.instructions, 'New instructions')
    assert.deepEqual(updated.modelSettings.fallbacks, chain)
    for (const key of ['modelSettings', 'memorySettings', 'sandboxSettings', 'avatar', 'runLimits']) {
        assert.equal(writes[0][key], null, key)
    }
    await assert.rejects(request('updateBot', { ...scope, saved, instructions: 'Stale edit' }), StaleDefinition)
    assert.equal(writes.length, 1)
})

function createInput() {
    return {
        name: 'Scout',
        instructions: '',
        modelConnectionId: ids.connection,
        model: 'night-planner',
        requestId: ids.request,
    }
}

test('character edits use the avatar conflict check and leave other definition fields alone', () => {
    const character = { family: 'orbit', color: 'jade', expression: 'bright', tilt: 'level' }
    const saved = readBotDetail(detail({ avatar: { emoji: 'S', fileId: null } }))
    const edits = editsFromAction({ symbol: '', avatar: { character } })
    const plan = planSave(saved, saved, edits)
    assert.equal(plan.ok, true)
    assert.deepEqual(plan.body.avatar, { ...saved.avatar, emoji: null, character })
    assert.equal(plan.body.modelSettings, null)
    assert.equal(plan.body.simliFaceId, null)
    const reloaded = readBotDetail({ ...saved, avatar: plan.body.avatar })
    assert.deepEqual(toCrewDefinition(draftFrom(reloaded)).character, character)
    assert.equal(updateRequest(reloaded, { instructions: 'New instructions' }).avatar, null)
    assert.deepEqual(updateRequest(reloaded, { avatar: { emoji: 'S' } }).avatar.character, character)
    assert.equal(updateRequest(reloaded, { avatar: { character: null } }).avatar.character, null)
    assert.deepEqual(planSave(saved, reloaded, { avatar: { character: { ...character, tilt: 'left' } } }),
        { ok: false, fields: ['avatar'] })
})
