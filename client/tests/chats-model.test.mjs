import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { newChatRows, offeredModel, readChatsModel, settingRows } from '../src/chatsModel.ts'
import { chatsModelActions, handleChatsModel } from '../src/chatsModelHandlers.ts'
import { ApiError } from '../src/http.ts'
import { conversationKey } from '../src/modelChoice.ts'

const spaceId = randomUUID(), connection = randomUUID()
const named = model => ({ modelConnectionId: connection, model, name: 'Sample ' + model, connectionName: 'Sample plan' })
const state = { chosen: null, byDefault: null, current: named('small') }
const offered = {
    models: ['small', 'large'].map(model => ({ model, name: 'Sample ' + model, connectionId: connection, provider: 'Sample plan', webSearch: false })),
    unavailable: [],
}
const facts = new Map([[conversationKey('small', connection), ['Holds 64k tokens']]])

test('the setting is read, chosen and cleared at the address of your chats', async () => {
    const calls = []
    const http = { spaceId, request: async (...call) => {
        calls.push(call)
        return { status: 200, value: state }
    } }
    const path = `/api/spaces/${spaceId}/chats/model`
    assert.deepEqual(chatsModelActions, ['chatsModel', 'setChatsModel'])
    assert.deepEqual(await handleChatsModel(http, 'chatsModel'), state)
    await handleChatsModel(http, 'setChatsModel', { model: 'large', connection })
    await handleChatsModel(http, 'setChatsModel')
    assert.deepEqual(calls, [
        ['GET', path],
        ['PUT', path, { modelConnectionId: connection, model: 'large' }],
        ['PUT', path, { modelConnectionId: null, model: null }],
    ])
    // Half a choice would clear the setting without a word.
    await assert.rejects(handleChatsModel(http, 'setChatsModel', { model: 'large' }), /Choose a model/)
    await assert.rejects(handleChatsModel({ ...http, spaceId: '' }, 'chatsModel'), /Choose a space first/)
    assert.equal(calls.length, 3)
    const refused = { spaceId, request: async () => { throw new ApiError(403, 'No') } }
    await assert.rejects(handleChatsModel(refused, 'setChatsModel'), /Only owners and admins/)
})

test('an answer that cannot be read is refused, and no model at all is an answer', () => {
    const nothing = { chosen: null, byDefault: null, current: null }
    assert.deepEqual(readChatsModel(nothing), nothing)
    for (const wrong of [null, [], {}, { ...state, current: { model: 'small' } }, { ...state, chosen: 'small' }])
        assert.throws(() => readChatsModel(wrong), /could not be read/)
})

test('the first row of the setting says which model the bot defaults mean', () => {
    const [first, ...rest] = settingRows({ ...state, byDefault: named('large') }, offered, facts)
    assert.deepEqual([first.key, first.name, first.facts], ['', 'Same as Bot defaults', ['Sample large']])
    assert.deepEqual(rest.map(row => row.name), ['Sample large', 'Sample small'])
    // With no default nothing changes, and the row says so.
    assert.deepEqual(settingRows(state, offered, facts)[0].facts, ['No default is set, so Sample small stays', 'Holds 64k tokens'])
})

test('a new chat starts on the current model until another is chosen', () => {
    const [first, large] = newChatRows(state.current, offered, facts)
    assert.deepEqual([first.key, first.name, first.facts], ['', 'Default model', ['Sample small', 'Holds 64k tokens']])
    assert.equal(offeredModel(offered, first.key), undefined)
    assert.equal(offeredModel(offered, large.key).model, 'large')
})
