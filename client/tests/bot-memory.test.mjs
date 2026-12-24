import test from 'node:test'
import assert from 'node:assert/strict'
import {
    DefinitionProblem,
    StaleDefinition,
    draftFrom,
    editsFromAction,
    previewDefinition,
    readBotDetail,
    updateRequest,
    validateDefinition,
} from '../src/botDefinition.ts'
import { handleBotDefinition, saveBotDefinition } from '../src/botDefinitionHandlers.ts'
import {
    memoryEditsFrom,
    projectMemory,
    startChoices,
} from '../src/botMemory.ts'
import { loadBotMemory, saveBotMemory } from '../src/botMemoryHandlers.ts'
import { memoryLimitsDraft } from '../src/memoryLimitsDraft.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    connection: '22222222-2222-4222-8222-222222222222',
    fallbackA: '33333333-3333-4333-8333-333333333333',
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
            fallbacks: [{ connectionId: ids.fallbackA, model: 'first-fallback' }],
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

test('legacy compaction words load as the nearest strategy and a custom percent stays listed', () => {
    const bot = readBotDetail(detail({ memorySettings: { ...detail().memorySettings, compaction: 'truncation', compactAtPercent: 60 } }))
    assert.equal(bot.memorySettings.compaction, 'sliding_window')
    const projection = projectMemory(bot, { contextSize: 128000, maxOutputTokens: 4096 })
    assert.equal(projection.compaction.value, 'sliding_window')
    assert.equal(projection.compactAt.inherited, false)
    assert.equal(projection.compactAt.value, '60')
    assert.equal(startChoices(bot.memorySettings).some((choice) => choice.value === '60'), true)
    assert.equal(projection.keepRecentMessages.placeholder, '6')
    assert.match(projection.keepRecentMessages.hint, /dropped/)
})

test('an inherited start uses the default share and a token count wins when both are stored', () => {
    const inherited = projectMemory(saved(), { contextSize: 128000, maxOutputTokens: 4096 })
    assert.equal(inherited.compactAt.inherited, true)
    assert.equal(inherited.compactAt.value, '50')
    assert.equal(inherited.startTokens, 61952)
    const both = saved()
    both.memorySettings = { ...both.memorySettings, compactAtTokens: 8000, compactAtPercent: 75 }
    const projection = projectMemory(both, { contextSize: 128000, maxOutputTokens: 4096 })
    assert.equal(projection.compactAt.tokens, true)
    assert.equal(projection.startTokens, 8000)
    assert.equal(projection.compactAtTokens.shown, true)
})

test('memory edits coerce strings, clear to inheritance, and keep note limits when only compaction changes', () => {
    const bot = saved()
    const body = updateRequest(bot, memoryEditsFrom({ compaction: 'sliding_window', compactAt: '75', keepRecentMessages: '8' }))
    assert.equal(body.memorySettings.compaction, 'sliding_window')
    assert.equal(body.memorySettings.compactAtPercent, 75)
    assert.equal(body.memorySettings.compactAtTokens, null)
    assert.equal(body.memorySettings.keepRecentMessages, 8)
    assert.equal(body.memorySettings.maxNoteCharacters, 2000)
    assert.equal(body.memorySettings.maxNotesCharacters, 20000)
    assert.equal(body.runLimits, null)
    const cleared = updateRequest(bot, memoryEditsFrom({ useDefaultStart: true, keepRecentMessages: '', maxNoteCharacters: null }))
    assert.equal(cleared.memorySettings.compactAtTokens, null)
    assert.equal(cleared.memorySettings.compactAtPercent, null)
    assert.equal(cleared.memorySettings.keepRecentMessages, null)
    assert.equal(cleared.memorySettings.maxNoteCharacters, null)
    assert.equal(cleared.memorySettings.maxNotesCharacters, 20000)
    const tokens = updateRequest(bot, { memorySettings: { compactAtTokens: '12000' } })
    assert.equal(tokens.memorySettings.compactAtTokens, 12000)
    assert.equal(tokens.memorySettings.compactAtPercent, null)
})

test('the two search limits are kept, cleared and refused like the other limits, and hidden without a server for them', () => {
    const bot = saved()
    assert.equal(projectMemory(bot, {}).maxSearchResults.shown, false)
    const edited = memoryEditsFrom({ maxSearchResults: '4', maxSearchCharacters: null })
    const body = updateRequest(bot, edited)
    assert.equal(body.memorySettings.maxSearchResults, 4)
    assert.equal(body.memorySettings.maxSearchCharacters, null)
    assert.equal(body.memorySettings.maxNoteCharacters, 2000)
    const limited = saved()
    limited.memorySettings = { ...limited.memorySettings, maxSearchResults: 4, maxSearchCharacters: null }
    const shown = projectMemory(limited, {})
    assert.deepEqual([shown.maxSearchResults.text, shown.maxSearchCharacters.text, shown.maxSearchResults.shown], ['4', '', true])
    assert.match(memoryLimitsDraft(limited, { maxSearchResults: '0' }, {}).problems.behavior, /search limit of 1 or more/)
    assert.deepEqual(memoryLimitsDraft(limited, { maxSearchResults: '' }, {}).edits.memorySettings, { maxSearchResults: '' })
})

test('definition actions read top-level memory fields and refuse a bad threshold without writing', () => {
    const bot = saved()
    const patch = editsFromAction({
        memoryEnabled: true,
        compaction: 'none',
        compactAtPercent: '25',
        keepRecentMessages: '',
        maxNotesCharacters: '9000',
    })
    const preview = previewDefinition(bot, patch)
    assert.equal(preview.memorySettings.enabled, true)
    assert.equal(preview.memorySettings.compaction, 'summarization')
    assert.equal(preview.memorySettings.compactAtPercent, 25)
    assert.equal(preview.memorySettings.keepRecentMessages, null)
    assert.equal(preview.memorySettings.maxNotesCharacters, 9000)
    assert.equal(preview.memorySettings.maxNoteCharacters, 2000)
    assert.match(validateDefinition(bot, { memorySettings: { compactAtTokens: 0 } }), /above zero/)
    assert.match(validateDefinition(bot, { memorySettings: { compactAtPercent: 101 } }), /1 to 100/)
    assert.match(validateDefinition(bot, { memorySettings: { keepRecentMessages: -1 } }), /cannot be negative/)
    assert.equal(validateDefinition(bot, { memorySettings: { compactAtTokens: 'hot' } }), 'The size at which a thread is shortened is a whole number of tokens.')
    assert.equal(validateDefinition(bot, { memorySettings: { compaction: 'forever' } }), 'Choose how long threads are kept short: summarization or sliding_window.')
})

test('a locked space refuses turning memory on and still allows a compaction edit while memory stays off', () => {
    const locked = locks({ memoryChangeable: false, memoryEnabled: false })
    assert.match(validateDefinition(saved(), { memorySettings: { enabled: true } }, locked), /memory off/)
    assert.equal(validateDefinition(saved(), { memorySettings: { compaction: 'sliding_window' } }, locked), null)
    const projection = projectMemory(saved(), { locks: locked })
    assert.equal(projection.enabled.locked, true)
    assert.match(projection.enabled.notice, /memory off/)
})

test('load and save memory through the definition path, including stale compaction and lossless siblings', async () => {
    let current = detail()
    const writes = []
    const http = client(async ({ method, path, body }) => {
        if (method === 'GET' && path === defaultsPath) return { status: 200, value: defaults() }
        if (method === 'GET' && path === definitionPath) return { status: 200, value: current }
        if (method === 'PUT' && path === definitionPath) {
            writes.push(body)
            current = {
                ...current,
                instructions: body.instructions ?? current.instructions,
                memorySettings: body.memorySettings ?? current.memorySettings,
            }
            return { status: 200, value: current }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const loaded = await loadBotMemory(http, ids.bot)
    assert.equal(loaded.projection.enabled.value, false)
    assert.equal(loaded.definition.maxNoteCharacters, 2000)
    const savedView = await saveBotMemory(http, loaded.draft, { compaction: 'sliding_window', compactAtTokens: 4000 })
    assert.equal(writes[0].memorySettings.compaction, 'sliding_window')
    assert.equal(writes[0].memorySettings.compactAtTokens, 4000)
    assert.equal(writes[0].memorySettings.maxNoteCharacters, 2000)
    assert.equal(writes[0].runLimits, null)
    assert.equal(writes[0].modelSettings, null)
    assert.equal(savedView.projection.compactAt.tokens, true)
    const kept = await handleBotDefinition(http, 'updateBot', {
        bot: ids.bot,
        saved: savedView.definition.saved,
        instructions: 'Look twice.',
    })
    assert.equal(kept.instructions, 'Look twice.')
    assert.equal(writes[1].memorySettings, null)
    assert.equal(kept.memorySettings.maxNoteCharacters, 2000)
    current = detail({
        memorySettings: { ...detail().memorySettings, compaction: 'sliding_window', keepRecentMessages: 2 },
    })
    await assert.rejects(
        saveBotDefinition(http, { ...draftFrom(saved()), edits: { memorySettings: { compaction: 'sliding_window' } } }),
        (error) => error instanceof StaleDefinition && error.fields.includes('memorySettings'),
    )
    const invalid = client(async () => ({ status: 200, value: detail() }))
    await assert.rejects(
        saveBotMemory(invalid, draftFrom(saved()), { compactAtPercent: 0 }),
        DefinitionProblem,
    )
    assert.equal(invalid.calls.length, 0)
})
