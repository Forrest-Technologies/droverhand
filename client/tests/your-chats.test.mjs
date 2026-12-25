import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { chatSections, inbox } from '../src/chatIndex.ts'
import { destinations } from '../src/jumpSearch.ts'
import { linkedChat, readScreen } from '../src/screenRoutes.ts'
import { handleThread } from '../src/threadHandlers.ts'

const spaceId = randomUUID()
const own = {
    id: randomUUID(), botId: spaceId, isMain: false, isShared: false, isYours: true,
    title: 'Weekend trails', lastActivityAt: '2026-12-18T12:00:00Z',
}

test('a new page reads the sidebar without starting a chat or looking up a host', async () => {
    const screen = readScreen('/chats/new')
    assert.deepEqual(screen, { tab: 'Chats', create: true })
    const actions = []
    const result = await linkedChat(screen, async action => {
        actions.push(action)
        return []
    })
    assert.equal(result.thread, undefined)
    assert.deepEqual(actions, ['bots', 'inbox'])
})

test('starting, paging and opening your chats never uses a bot address', async () => {
    const calls = []
    const http = { spaceId, request: async (method, path) => {
        calls.push([method, path])
        return {
            status: method === 'POST' ? 201 : 200,
            value: path.endsWith('/chats') && method === 'GET' ? { chats: [own] } : own,
        }
    } }
    const chat = await handleThread(http, 'startChat')
    assert.equal(chat.isYours, true)
    assert.equal((await handleThread(http, 'yourChats')).chats[0].title, own.title)
    assert.equal((await handleThread(http, 'thread', { thread: chat.id })).isYours, true)
    const base = '/api/spaces/' + spaceId
    assert.deepEqual(calls, [
        ['POST', base + '/chats'], ['GET', base + '/chats'], ['GET', base + '/threads/' + chat.id],
    ])
})

test('attention rises above bots, side chats follow their bot, and your chats use titles alone', () => {
    const bots = ['First', 'Second'].map(name => ({ id: randomUUID(), name, handle: name, status: 'active' }))
    const side = { ...own, id: randomUUID(), isYours: false, botId: bots[0].id, title: 'Weekend' }
    const waiting = { ...own, id: randomUUID(), attention: { waitingForYou: true } }
    const empty = { ...own, id: randomUUID(), title: null, lastActivityAt: '2026-12-16T12:00:00Z' }
    const rows = chatSections(inbox(bots, [empty, side, own, waiting], ''), bots.map(bot => ({ bot, depth: 0 })))
    assert.deepEqual(rows.map(r => r.id), [waiting.id, bots[0].id, side.id, bots[1].id, own.id, empty.id])
    assert.equal(rows[0].heading, 'Needs attention')
    assert.equal(rows[4].heading, 'Your chats')
    assert.equal(rows[4].title, own.title)
    assert.equal(rows[4].bot, undefined)
    assert.equal(rows[4].detailText, '')
    assert.equal(rows[5].title, 'New chat')
    const jump = destinations([], [own], false).find(r => r.place.kind === 'chat')
    assert.equal(jump.title, own.title)
    assert.equal(jump.detail, undefined)
})

test('personal alerts respect preview privacy without reading bot mute settings', async () => {
    const { prepareAlert } = await import('../src/appAlerts.ts')
    const alerts = [{ thread: own.id, bot: spaceId, kind: 'failed' }]
    const calls = []
    const request = async action => calls.push(action)
    for (const level of ['private', 'standard', 'detailed']) {
        const notice = await prepareAlert(request, alerts, [], [own], level)
        assert.ok(notice)
        assert.equal(notice.title.includes(own.title), level === 'detailed')
    }
    assert.ok(!calls.includes('botNotify'))
})

test('a busy or waiting bot keeps its side chats ahead of the next bot', () => {
    const bots = ['First', 'Second'].map(name => ({ id: randomUUID(), name, handle: name, status: 'active' }))
    const side = { ...own, id: randomUUID(), isYours: false, botId: bots[0].id }
    for (const state of [{ activeRunId: randomUUID() }, { attention: { waitingForYou: true } }]) {
        const main = { ...side, id: randomUUID(), isMain: true, ...state }
        const rows = chatSections(inbox(bots, [main, side], ''), bots.map(bot => ({ bot, depth: 0 })))
        assert.deepEqual(rows.map(row => row.id), [main.id, side.id, bots[1].id])
        assert.equal(rows[1].heading, undefined)
        assert.equal(rows[2].heading, 'Bots')
    }
})
