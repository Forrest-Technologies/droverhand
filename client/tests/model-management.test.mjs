import assert from 'node:assert/strict'
import test from 'node:test'
import { randomUUID } from 'node:crypto'
import { handleBotEditor } from '../src/botEditorHandlers.ts'
import { handleCatalogSettings } from '../src/catalogSettingsHandlers.ts'
import { readModelCatalogEntry, StaleModelCatalogSettings } from '../src/catalogSettings.ts'
import { canReset, catalogFavorites, modelChange, modelDraft, visibleModels } from '../src/modelCatalog.ts'

const connection = randomUUID()
const model = 'sample/research'
function sample() {
    return readModelCatalogEntry({
        model, displayName: 'Sample researcher', lastSeenAt: '2026-12-19T12:00:00Z', state: 'available',
        capabilities: {
            contextSize: 8192, maxOutputSize: 1024, toolCalling: true, streaming: true, vision: true,
            reasoning: true, reasoningEfforts: ['medium'], structuredOutput: false, webSearch: false,
            voiceSetByOperator: true, speechToText: true,
        },
        price: { inputPerMillion: 0, outputPerMillion: 5, cachedInputPerMillion: null, currency: 'USD' },
        operatorSet: ['maxOutputSize', 'inputPerMillion'], privacyMode: null, traits: [],
    })
}

test('model favorites match the connection and model, and feature searches preserve favorites first', () => {
    const other = randomUUID()
    const models = [
        { connectionId: connection, model, favorite: true },
        { connectionId: other, model, favorite: false },
        { connectionId: connection, model: 'second', favorite: false },
    ]
    const first = sample()
    const second = { ...first, model: 'second', displayName: 'Sample second' }
    const favorites = catalogFavorites({ models }, connection)
    assert.equal(catalogFavorites({ models }, other).get(model), false)
    assert.deepEqual(visibleModels([second, first], ' Tool CALLS ', favorites, false), [first, second])
    assert.deepEqual(visibleModels([second, first], 'second', favorites, true), [])
    assert.deepEqual(visibleModels([second, first], 'sample/', favorites, true), [first])
    assert.deepEqual(visibleModels([second, first], 'researcher', new Map(), false), [first])
})

test('catalog detail keeps full settings only for the requested model and rejects a vanished row', async () => {
    const entry = sample()
    const http = { spaceId: randomUUID(), request: async () => ({ status: 200, value: [entry] }) }
    const result = await handleBotEditor(http, 'catalog', { connection, detail: model })
    assert.deepEqual(result, entry)
    const rows = await handleBotEditor(http, 'catalog', { connection })
    assert.equal('price' in rows[0], false)
    await assert.rejects(handleBotEditor(http, 'catalog', { connection, detail: 'gone' }), /no longer listed/)
})

test('draft shows only overrides and can clear one without freezing provider values', () => {
    const entry = sample()
    const draft = modelDraft(entry)
    assert.equal(draft.capabilities.contextSize, null)
    assert.equal(draft.capabilities.maxOutputSize, 1024)
    assert.equal(draft.pricing.inputPerMillion, 0)
    assert.equal(draft.pricing.outputPerMillion, null)
    assert.equal(modelChange(entry, draft, true), null)
    draft.capabilities.maxOutputSize = ''
    draft.capabilities.reasoningEfforts = ['low', 'high']
    assert.deepEqual(modelChange(entry, draft, true), {
        action: 'setModelSettings', args: { capabilities: { maxOutputSize: '', reasoningEfforts: ['low', 'high'] } },
    })
    const prices = modelDraft(entry)
    prices.pricing.inputPerMillion = ''
    prices.pricing.currency = 'EUR'
    assert.throws(() => modelChange(entry, prices, true), /Enter a price/)
    prices.pricing.cachedInputPerMillion = '0.001'
    assert.deepEqual(modelChange(entry, prices, true).args.pricing,
        { inputPerMillion: '', cachedInputPerMillion: '0.001', currency: 'EUR' })
})

test('compatible vision distinguishes provider default from forced off, voice edits stay partial', () => {
    const entry = sample()
    entry.operatorSet.push('vision')
    entry.capabilities.visionSetByOperator = true
    const draft = modelDraft(entry)
    draft.capabilities.vision = null
    assert.deepEqual(modelChange(entry, draft, true), { action: 'setModelVision', args: { readsImages: false } })
    assert.deepEqual(modelChange(entry, draft, false).args, { capabilities: { vision: null } })
    draft.capabilities.vision = false
    assert.deepEqual(modelChange(entry, draft, true).args, { capabilities: { vision: false } })
    const voice = modelDraft(entry)
    voice.voice = { speechToText: true, realtimeVoice: true }
    assert.deepEqual(modelChange(entry, voice, true), { action: 'setModelVoice', args: { realtimeVoice: true } })
})

test('guarded reset blocks changed, unknown and missing overrides before any DELETE', async () => {
    const previous = sample()
    const current = sample()
    const calls = []
    const http = {
        spaceId: randomUUID(),
        request: async (method, path) => {
            calls.push([method, path])
            return { status: 200, value: [current] }
        },
    }
    const reset = () => handleCatalogSettings(http, 'clearModelSettings', { connection, model, previous })
    current.price.inputPerMillion = 1
    await assert.rejects(reset(), StaleModelCatalogSettings)
    current.price.inputPerMillion = 0
    assert.equal(canReset(current), true)
    current.operatorSet.push('futurePrice')
    assert.equal(canReset(current), false)
    await assert.rejects(reset(), StaleModelCatalogSettings)
    current.operatorSet.pop()
    current.model = 'other'
    await assert.rejects(reset(), error => error.status === 404)
    assert.deepEqual(calls.map(([method]) => method), ['GET', 'GET', 'GET'])
    current.model = model
    await reset()
    assert.deepEqual(calls.at(-1), [
        'DELETE', `/api/spaces/${http.spaceId}/model-connections/${connection}/model-settings?model=sample%2Fresearch`,
    ])
})

test('a newer explicit vision refusal cannot be replaced by an older edit of inherited vision', async () => {
    const previous = sample()
    previous.capabilities.vision = false
    const current = structuredClone(previous)
    current.operatorSet.push('vision')
    const calls = []
    const http = {
        spaceId: randomUUID(),
        request: async method => {
            calls.push(method)
            return { status: 200, value: [current] }
        },
    }
    await assert.rejects(handleCatalogSettings(http, 'setModelVision', {
        connection, model, readsImages: true, previous,
    }), StaleModelCatalogSettings)
    assert.deepEqual(calls, ['GET'])
})
