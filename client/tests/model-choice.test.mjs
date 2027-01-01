import assert from 'node:assert/strict'
import test from 'node:test'
import { readCatalog } from '../src/botEditor.ts'
import { readCatalogModels, readerChoices } from '../src/botModel.ts'
import {
    canChoose, conversationChoices, conversationKey, favoritesFirst, findModels, modelChoices, modelFacts, noMatch, noPrice,
    noLongerOffered, readerRows, withValue,
} from '../src/modelChoice.ts'

const none = { toolCalling: true, vision: false, reasoning: false, webSearch: false, imageGeneration: false, streaming: true }
function entry(model, more = {}) {
    return {
        model, displayName: more.displayName ?? model, state: 'available', lastSeenAt: '2026-12-19T12:00:00Z',
        capabilities: { ...none, reasoningEfforts: [], structuredOutput: false, ...more.capabilities },
        price: { inputPerMillion: null, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD', ...more.price },
        privacyMode: more.privacyMode ?? null, traits: more.traits ?? [], operatorSet: null,
        ...(more.state && { state: more.state }),
    }
}
const rows = (...items) => modelChoices(readCatalog(items))

test('A row says price, context and abilities in order', () => {
    const [row] = rows(entry('sample/large', {
        displayName: 'Sample large',
        price: { inputPerMillion: 0.5, outputPerMillion: 12, currency: 'EUR' },
        capabilities: { contextSize: 128000, vision: true, reasoning: true, webSearch: true, imageGeneration: true },
        privacyMode: 'zero retention', traits: ['default'],
    }))
    assert.equal(row.name, 'Sample large')
    assert.deepEqual(row.facts, [
        'EUR 0.50 in, EUR 12.00 out per million tokens', 'Holds 128k tokens', 'Reads images', 'Calls tools', 'Reasons',
        'Searches the web', 'Makes images', 'zero retention', 'Provider default',
    ])
    const facts = contextSize => modelFacts(entry('a', { capabilities: { contextSize } }))[1]
    assert.equal(facts(8192), 'Holds 8,192 tokens')
    assert.equal(facts(10000), 'Holds 10,000 tokens')
    assert.equal(facts(1048576), 'Holds 1,049k tokens')
    assert.equal(facts(undefined), 'Calls tools', 'a size nobody knows is not mentioned')
})

test('Catalog rows read decimal prices returned as strings by the API', () => {
    const item = entry('sample', { price: { inputPerMillion: '2', outputPerMillion: '10.00' } })
    const expected = 'USD 2.00 in, USD 10.00 out per million tokens'
    assert.equal(rows(item)[0].facts[0], expected)
    assert.equal(readCatalogModels([item])[0].facts[0], expected)
    for (const value of ['', ' ', '12 USD', 'Infinity', false]) {
        assert.equal(rows(entry('sample', { price: { inputPerMillion: value } }))[0].facts[0], noPrice)
    }
})

test('An unknown price is said', () => {
    assert.equal(rows(entry('a'))[0].facts[0], 'Price not known')
    const price = (inputPerMillion, outputPerMillion) => modelFacts(entry('a', { price: { inputPerMillion, outputPerMillion } }))[0]
    assert.equal(price(0, 0), 'USD 0.00 in, USD 0.00 out per million tokens', 'a free model is not an unknown one')
    assert.equal(price(0.075, 0.0004), 'USD 0.075 in, USD 0.0004 out per million tokens')
    assert.equal(price(1, null), 'USD 1.00 in per million tokens, out not known')
})

test('An unknown price is said honestly and search filters rows', () => {
    const list = rows(entry('a', { displayName: 'Sample one' }), entry('b', {
        displayName: 'Sample two', price: { inputPerMillion: 1, outputPerMillion: 2 },
    }))
    assert.deepEqual(findModels(list, 'not known').map(row => row.model), ['a'])
    assert.equal(list.filter(row => row.facts.includes(noPrice)).length, 1)
})

test('A model that cannot call tools says so', () => {
    const [row] = rows(entry('a', { capabilities: { toolCalling: false, vision: true } }))
    assert.deepEqual(row.facts, ['Price not known', 'Reads images', 'Cannot call tools'])
})

test('The provider default is marked', () => {
    const list = rows(entry('b'), entry('a'), entry('z', { traits: ['fast', 'default'] }))
    assert.deepEqual(list.map(row => row.model), ['z', 'a', 'b'], 'and comes before the others')
    assert.ok(list[0].facts.includes('Provider default'))
    assert.equal(list[1].facts.includes('Provider default'), false)
})

test('Available models come before ones no longer offered', () => {
    const items = readCatalog([
        entry('a', { state: 'missing', traits: ['default'] }), entry('model 10'), entry('model 9'), entry('c', { traits: ['default'] }),
    ])
    const list = modelChoices(items)
    assert.deepEqual(list.map(row => row.model), ['c', 'model 9', 'model 10', 'a'], 'the default, then by name')
    assert.equal(list[3].facts[0], 'No longer offered')
    const liked = favoritesFirst(list, new Map([['a', true], ['model 10', true]]))
    assert.deepEqual(liked.map(row => row.model), ['model 10', 'c', 'model 9', 'a'], 'favorites still offered go first')
})

test('Every word of the query must match', () => {
    const list = rows(entry('sample/large-1', { displayName: 'Large sample' }), entry('sample/small-1', { displayName: 'Small sample' }))
    assert.deepEqual(findModels(list, 'SAMPLE large').map(row => row.model), ['sample/large-1'])
    assert.deepEqual(findModels(list, 'large small'), [])
    assert.deepEqual(findModels(list, '  '), list)
    assert.equal(noMatch(' large small '), 'No model matches “large small”.')
})

test('Search matches a fact', () => {
    const list = rows(entry('a', { capabilities: { vision: true } }), entry('b', { capabilities: { contextSize: 200000 } }))
    assert.deepEqual(findModels(list, 'images').map(row => row.model), ['a'])
    assert.deepEqual(findModels(list, '200k').map(row => row.model), ['b'])
    assert.equal(findModels(list, 'tool calls').length, 2, 'the words the list used before still find a model')
})

test('An unavailable model is offered only when it is the value', () => {
    const [row] = rows(entry('gone', { state: 'missing' }))
    assert.equal(canChoose(row, 'other'), false)
    assert.equal(canChoose(row), false)
    assert.equal(canChoose(row, 'gone'), true)
})

test('A typed ID becomes the value', () => {
    const list = rows(entry('a'))
    const typed = withValue(list, 'my-own/model')
    assert.deepEqual([typed[0].name, typed[0].key, typed.length], ['my-own/model', 'my-own/model', 2])
    assert.equal(canChoose(typed[0], 'my-own/model'), true)
    assert.equal(withValue(list, 'a'), list)
    assert.equal(withValue(list, ''), list)
})

test('The reader choice lists only models that read images', () => {
    const connection = { id: '11111111-1111-4111-8111-111111111111', name: 'Sample provider' }
    const readers = readerChoices([connection], { [connection.id]: readCatalogModels([
        entry('sees', { capabilities: { vision: true, contextSize: 32000 } }), entry('blind'),
        entry('gone', { capabilities: { vision: true }, state: 'missing' }),
    ]) })
    assert.deepEqual(readers.map(reader => reader.model), ['sees'])
    assert.deepEqual(readers[0].facts, ['Price not known', 'Holds 32k tokens', 'Reads images', 'Calls tools'])
    const options = [{ value: '', label: 'Its own model' }, { value: readers[0].value, label: 'sees', detail: 'Sample provider' }]
    const list = readerRows(options, readers)
    assert.deepEqual(list.map(row => [row.key, row.name, row.model]),
        [['', 'Use this bot’s model', ''], [readers[0].value, 'sees', 'sees']])
    assert.deepEqual(findModels(list, 'provider images').map(row => row.name), ['sees'])
    const gone = readerRows(
        [{ value: '', label: 'Off' }, { value: connection.id + '/missing', label: 'missing' }, options[1]],
        readers,
        'Off',
    )
    assert.deepEqual(gone[1], {
        key: connection.id + '/missing', model: 'missing', name: 'missing', facts: [noLongerOffered], unavailable: true,
    })
    assert.equal(canChoose(gone[1], connection.id + '/missing'), true)
    assert.equal(canChoose(gone[1], ''), false)
})

test('The conversation’s picker lists only what the server returns, with the bot’s own model first', () => {
    const connection = '11111111-1111-4111-8111-111111111111'
    const choice = {
        botModel: 'house', botModelName: 'House model', botModelConnectionId: connection, unavailable: [],
        models: [
            { name: 'Zebra', model: 'z', connectionId: connection, provider: 'Sample provider', webSearch: false },
            { name: 'Aster', model: 'a', connectionId: connection, webSearch: false },
        ],
    }
    const facts = new Map([
        [conversationKey('z', connection), ['Price not known', 'Reads images']],
        [conversationKey('hidden', connection), ['Reads images']],
        [conversationKey('house', connection), ['Calls tools']],
    ])
    const list = conversationChoices(choice, 'Atlas', facts)
    assert.deepEqual(list.map(row => row.name), ['Atlas’s own model', 'Aster', 'Zebra'])
    assert.deepEqual(list[0].facts, ['House model', 'Calls tools'])
    assert.deepEqual(list[1].facts, [], 'a model whose catalog could not be read keeps its name')
    assert.deepEqual(list[2].facts, ['Sample provider', 'Price not known', 'Reads images'])
    assert.equal(list[2].key, conversationKey('z', connection))
    assert.equal(list[0].key, conversationKey(undefined), 'no choice of its own is the bot’s model')
})

test('Two thousand models are read, ordered and searched whole', () => {
    const items = Array.from({ length: 2000 }, (_, at) => entry('vendor-' + at % 40 + '/model-' + at, {
        displayName: 'Sample model ' + at, price: { inputPerMillion: at / 100, outputPerMillion: at / 50 },
        capabilities: { contextSize: 8000 + at * 100, vision: at % 3 === 0, reasoning: at % 2 === 0 },
    }))
    const list = modelChoices(readCatalog(items))
    assert.equal(list.length, 2000, 'no count is refused or cut')
    const found = findModels(list, 'images 199')
    assert.ok(found.length > 0 && found.length < 20)
})
