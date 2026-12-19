import test from 'node:test'
import assert from 'node:assert/strict'
import {
    DefinitionProblem,
    StaleDefinition,
    draftFrom,
    editsFromAction,
    noLimit,
    previewDefinition,
    readBotDetail,
    updateRequest,
    validateDefinition,
} from '../src/botDefinition.ts'
import { handleBotDefinition, saveBotDefinition } from '../src/botDefinitionHandlers.ts'
import { limitsEditsFrom, projectLimits, readRunLimitOptions } from '../src/botLimits.ts'
import { memoryLimitsDraft } from '../src/memoryLimitsDraft.ts'
import { loadBotLimits, saveBotLimits } from '../src/botLimitsHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    space: '99999999-9999-4999-8999-999999999999',
}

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
            fallbacks: [],
            useSpaceFallbacks: true,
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
const defaultsPath = `/api/spaces/${ids.space}/bot-defaults`
const optionsPath = `/api/spaces/${ids.space}/bots/${ids.bot}/limits/options`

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
            maxSteps: 20,
            maxTokens: null,
            maxDelegations: 2,
            limitsChangeable: true,
        },
        openNetworkAllowed: false,
        desktopAllowed: false,
    }
}

function options(overrides = {}) {
    return { maxSteps: 40, maxTokens: 100000, maxDelegations: 4, ...overrides }
}

test('run-limit options treat a missing model-call ceiling as none and the integer sentinel as no limit', () => {
    const ceilings = readRunLimitOptions({ maxSteps: null, maxTokens: String(noLimit), maxDelegations: 3 })
    assert.equal(ceilings.maxSteps, null)
    assert.equal(ceilings.maxTokens, noLimit)
    assert.equal(ceilings.maxDelegations, 3)
    assert.equal(ceilings.maxJudgedChecks, undefined)
    assert.throws(() => readRunLimitOptions({ maxSteps: 'many' }), DefinitionProblem)
})

test('empty build and run limits inherit, and a partial run edit keeps the judged-check limit', () => {
    const bot = saved()
    const projection = projectLimits(bot, { ceilings: readRunLimitOptions(options()) })
    assert.equal(projection.maxChildren.inherited, true)
    assert.equal(projection.maxChildren.placeholder, "The space's cap")
    assert.equal(projection.maxTokens.inherited, true)
    assert.equal(projection.maxSteps.value, 20)
    assert.equal(projection.maxJudgedChecks.value, 4)
    assert.match(projection.maxSteps.hint, /40/)
    const body = updateRequest(bot, limitsEditsFrom({ maxSteps: '10', maxChildren: '3' }))
    assert.equal(body.runLimits.maxSteps, 10)
    assert.equal(body.runLimits.maxJudgedChecks, 4)
    assert.equal(body.runLimits.maxDelegations, 2)
    assert.equal(body.buildLimits.maxChildren, 3)
    assert.equal(body.buildLimits.maxDepthBelow, null)
    assert.equal(body.memorySettings, null)
    const cleared = previewDefinition(bot, limitsEditsFrom({ useDefaultRunLimits: true, maxDepthBelow: '' }))
    assert.equal(cleared.runLimits.maxSteps, null)
    assert.equal(cleared.runLimits.maxJudgedChecks, null)
    assert.equal(cleared.buildLimits.maxDepthBelow, null)
    const clearedBody = updateRequest(bot, limitsEditsFrom({ useDefaultRunLimits: true }))
    assert.equal(clearedBody.runLimits.maxSteps, null)
    assert.equal(clearedBody.runLimits.maxJudgedChecks, null)
})

test('definition actions read top-level limits and refuse values outside the range or the space ceiling', () => {
    const bot = saved()
    const patch = editsFromAction({
        maxChildren: '2',
        maxDepthBelow: '',
        maxSteps: 12,
        maxJudgedChecks: '0',
    })
    const preview = previewDefinition(bot, patch)
    assert.equal(preview.buildLimits.maxChildren, 2)
    assert.equal(preview.buildLimits.maxDepthBelow, null)
    assert.equal(preview.runLimits.maxSteps, 12)
    assert.equal(preview.runLimits.maxJudgedChecks, 0)
    assert.equal(preview.runLimits.maxDelegations, 2)
    assert.match(validateDefinition(bot, { buildLimits: { maxChildren: 1001 } }), /0 to 1000/)
    assert.match(validateDefinition(bot, { runLimits: { maxSteps: 0 } }), /1 or more/)
    assert.match(validateDefinition(bot, { runLimits: { maxDelegations: -1 } }), /0 or more/)
    assert.match(
        validateDefinition(bot, { runLimits: { maxSteps: 41 } }, undefined, readRunLimitOptions(options())),
        /most this space allows/,
    )
    assert.equal(validateDefinition(bot, { runLimits: { maxSteps: 40 } }, undefined, readRunLimitOptions(options())), null)
    const capped = locks({ limitsChangeable: false, maxSteps: 20, maxJudgedChecks: 4 })
    assert.match(validateDefinition(bot, { runLimits: { maxJudgedChecks: 5 } }, capped), /rule checks/)
    assert.equal(validateDefinition(bot, { runLimits: { maxJudgedChecks: 4 } }, capped), null)
})

test('load and save limits through the definition path, including stale run limits and lossless siblings', async () => {
    let current = detail()
    const writes = []
    const http = client(async ({ method, path, body }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET' && path === optionsPath) return { status: 200, value: options() }
        if (method === 'GET' && path === definitionPath) return { status: 200, value: current }
        if (method === 'PUT' && path === definitionPath) {
            writes.push(body)
            current = {
                ...current,
                instructions: body.instructions ?? current.instructions,
                buildLimits: body.buildLimits ?? current.buildLimits,
                runLimits: body.runLimits ?? current.runLimits,
            }
            return { status: 200, value: current }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const loaded = await loadBotLimits(http, ids.bot)
    assert.equal(loaded.ceilings.maxSteps, 40)
    assert.equal(loaded.definition.maxJudgedChecks, 4)
    const savedView = await saveBotLimits(http, loaded.draft, { maxSteps: 10, maxChildren: 3 })
    assert.equal(writes[0].runLimits.maxSteps, 10)
    assert.equal(writes[0].runLimits.maxJudgedChecks, 4)
    assert.equal(writes[0].buildLimits.maxChildren, 3)
    assert.equal(writes[0].memorySettings, null)
    assert.equal(writes[0].modelSettings, null)
    const kept = await handleBotDefinition(http, 'updateBot', {
        bot: ids.bot,
        saved: savedView.definition.saved,
        instructions: 'Look twice.',
    })
    assert.equal(kept.instructions, 'Look twice.')
    assert.equal(writes[1].runLimits, null)
    assert.equal(writes[1].buildLimits, null)
    assert.equal(kept.runLimits.maxJudgedChecks, 4)
    current = detail({ runLimits: { maxSteps: 8, maxTokens: null, maxDelegations: 2, maxJudgedChecks: 4 } })
    await assert.rejects(
        saveBotLimits(http, { ...draftFrom(saved()), edits: {} }, { maxSteps: 10 }),
        (error) => error instanceof StaleDefinition && error.fields.includes('runLimits'),
    )
    const invalid = client(async ({ path }) => {
        if (path === optionsPath) return { status: 200, value: options() }
        return { status: 200, value: detail() }
    })
    await assert.rejects(saveBotLimits(invalid, draftFrom(saved()), { maxSteps: 41 }), DefinitionProblem)
    assert.equal(invalid.calls.some((call) => call.method === 'PUT'), false)
})

test('Crew validates each section independently and retains the tightest known ceiling', () => {
    const bot = saved()
    const context = { locks: locks({ limitsChangeable: false, maxSteps: 23, maxTokens: 150000, maxJudgedChecks: 4 }) }
    const invalid = memoryLimitsDraft(bot, {
        start: 'tokens', compactAtTokens: '1.5', maxSteps: '24', maxNoteCharacters: '0', maxDepthBelow: '1001',
    }, context, options())
    assert.equal(invalid.needs, 'behavior')
    assert.match(invalid.problems.behavior, /positive/)
    assert.match(invalid.problems.compaction, /whole number/)
    assert.match(invalid.problems.runs, /23/)
    assert.match(invalid.problems.team, /1000/)
    assert.deepEqual(invalid.bounds, { maxSteps: 23, maxTokens: 100000, maxDelegations: 4, maxJudgedChecks: 4 })
    assert.equal(memoryLimitsDraft(bot, { maxJudgedChecks: '5' }, context).needs, 'runs')
    const unknown = memoryLimitsDraft(bot, { maxJudgedChecks: '2147483648' }, {})
    assert.equal(unknown.bounds.maxSteps, undefined)
    assert.equal(unknown.needs, 'runs')
    const reverted = memoryLimitsDraft(bot, {
        maxSteps: '020', maxDepthBelow: '', maxJudgedChecks: '4', start: 'default', keepRecentMessages: '6',
    }, { locks: locks({ maxSteps: 10 }) }, options())
    assert.equal(reverted.bounds.maxSteps, 40)
    assert.deepEqual(reverted.edits, {})
    assert.equal(reverted.needs, undefined)
})

test('Crew combines drafts, clears and explicit zero in the definition update', async () => {
    const bot = saved()
    const draft = memoryLimitsDraft(bot, {
        start: 'percent', compactAtPercent: '50', compactAtTokens: '9000', compaction: 'sliding_window',
        keepRecentMessages: '0', maxNoteCharacters: '', maxSteps: '', maxJudgedChecks: '0', maxDepthBelow: '0',
    }, { contextSize: 200000, maxOutputTokens: 8000 }, options())
    assert.equal(draft.needs, undefined)
    assert.equal(draft.memory.startTokens, 96000)
    const http = client(({ method, path, body }) => {
        if (path === optionsPath) return { status: 200, value: options() }
        assert.equal(path, definitionPath)
        if (method === 'GET') return { status: 200, value: bot }
        assert.equal(method, 'PUT')
        assert.deepEqual(body.memorySettings, {
            enabled: true, compaction: 'sliding_window', compactAtPercent: 50, compactAtTokens: null,
            keepRecentMessages: 0, maxNoteCharacters: null, maxNotesCharacters: 20000,
        })
        assert.deepEqual(body.runLimits, { maxSteps: null, maxTokens: null, maxDelegations: 2, maxJudgedChecks: 0 })
        assert.deepEqual(body.buildLimits, { maxDepthBelow: 0, maxChildren: null })
        assert.equal(body.modelSettings.temperature, 0)
        return { status: 200, value: { ...bot, memorySettings: body.memorySettings, runLimits: body.runLimits, buildLimits: body.buildLimits, modelSettings: body.modelSettings } }
    })
    const changed = await handleBotDefinition(http, 'updateBot', {
        bot: bot.id, saved: bot, locks: locks(), memoryEnabled: true, limits: { temperature: 0 }, ...draft.edits,
    })
    assert.equal(http.calls.filter(call => call.method === 'PUT').length, 1)
    const clear = memoryLimitsDraft(changed.saved, { start: 'default' }, { contextSize: 200000 })
    assert.equal(clear.memory.startTokens, 64000)
    assert.deepEqual(clear.edits.memorySettings, { compactAtTokens: null, compactAtPercent: null })
})

test('Crew requests space ceilings only for editing and keeps unavailable bounds distinct', async () => {
    let available = true
    const http = client(({ method, path }) => {
        assert.equal(method, 'GET')
        if (path === defaultsPath) return { status: 200, value: defaults() }
        if (path === definitionPath) return { status: 200, value: detail() }
        assert.equal(path, optionsPath)
        return available ? { status: 200, value: options() } : { status: 404 }
    })
    const read = (includeRunCeilings) => handleBotDefinition(http, 'definition', { bot: ids.bot, includeRunCeilings })
    assert.equal((await read(false)).runCeilings, undefined)
    assert.equal(http.calls.some(call => call.path === optionsPath), false)
    const edit = await read(true)
    assert.deepEqual(edit.runCeilings, readRunLimitOptions(options()))
    assert.equal(edit.runCeilings.maxJudgedChecks, undefined)
    available = false
    const unavailable = await read(true)
    assert.equal(unavailable.runCeilings, undefined)
    assert.equal(unavailable.maxJudgedChecks, 4)
})
