import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { label } from '../src/client.ts'
import { changes, inboxTitle, mergeThreadTitle, sidebarTitles } from '../src/signals.ts'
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

test('attention rises above bots, side chats follow the whole crew, and your chats use titles alone', () => {
    const bots = ['First', 'Second'].map(name => ({ id: randomUUID(), name, handle: name, status: 'active' }))
    const side = { ...own, id: randomUUID(), isYours: false, botId: bots[0].id, title: 'Weekend' }
    const waiting = { ...own, id: randomUUID(), attention: { waitingForYou: true } }
    const empty = { ...own, id: randomUUID(), title: null, lastActivityAt: '2026-12-16T12:00:00Z' }
    const rows = chatSections(inbox(bots, [empty, side, own, waiting], ''), bots.map(bot => ({ bot, depth: 0 })))
    assert.deepEqual(rows.map(r => r.id), [waiting.id, bots[0].id, bots[1].id, side.id, own.id, empty.id])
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

test('thread.changed refreshes the open title and the same list row without changing activity', () => {
    const other = { ...own, id: randomUUID(), lastActivityAt: '2026-12-19T12:00:00Z' }
    const rows = thread => chatSections(inbox([], [thread, other], ''), [])
    const before = rows(own)
    const signal = { kind: 'thread.changed', threadId: own.id }
    assert.deepEqual(changes([signal], own.id), { inbox: true, history: true, reactions: [] })
    assert.equal(changes([signal], other.id).history, false)
    const next = { ...own, title: '<b>Weekend trail closures</b>' }
    const after = rows(next)
    assert.deepEqual(after.map(row => row.id), before.map(row => row.id))
    const busy = { ...own, activeRunId: randomUUID() }
    const header = inboxTitle(busy, [other, next])
    assert.equal(label(header), next.title)
    assert.equal(header.activeRunId, busy.activeRunId)
    // A newer inbox response keeps the model title even if an earlier history fetch returns a fallback.
    assert.equal(mergeThreadTitle(own, 1, { number: 2, list: [other, next] }, header).title, next.title)
    // Opening a chat with a fresher history response updates a stale sidebar row.
    assert.equal(mergeThreadTitle(next, 2, { number: 2, list: [other, own] }, own).title, next.title)
    // A pre-send placeholder (no title yet) never clears a title that inbox already delivered.
    const blank = { ...own, title: undefined }
    assert.equal(mergeThreadTitle(blank, undefined, { number: 2, list: [other, next] }).title, next.title)
    assert.equal(mergeThreadTitle(blank, undefined, undefined, next).title, next.title)
    // A non-empty history title is kept when no newer inbox response arrived after the fetch began.
    assert.equal(mergeThreadTitle(next, 2, { number: 1, list: [other, own] }, own).title, next.title)
    assert.equal(inboxTitle(busy, [other]), busy)
    assert.deepEqual(sidebarTitles([other, busy], [next]), [other, header])
    assert.deepEqual(sidebarTitles([other], [next]), [other])
    assert.equal(after[1].title, label(next))
    assert.equal(after[1].thread.lastActivityAt, own.lastActivityAt)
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

test('a busy or waiting bot never promotes unrelated side chats', () => {
    const bots = ['First', 'Second'].map(name => ({ id: randomUUID(), name, handle: name, status: 'active' }))
    const side = { ...own, id: randomUUID(), isYours: false, botId: bots[0].id }
    for (const state of [{ activeRunId: randomUUID() }, { attention: { waitingForYou: true } }]) {
        const main = { ...side, id: randomUUID(), isMain: true, ...state }
        const rows = chatSections(inbox(bots, [main, side], ''), bots.map(bot => ({ bot, depth: 0 })))
        assert.deepEqual(rows.map(row => row.id), [main.id, bots[1].id, side.id])
        assert.equal(rows[1].heading, 'Bots')
        assert.equal(rows[2].heading, 'Side chats')
    }
})

test('side chats have one section after all bots even when several bots need attention', () => {
    const bots = ['First', 'Second', 'Third'].map(name => ({ id: randomUUID(), name, handle: name, status: 'active' }))
    const side = bot => ({ ...own, id: randomUUID(), isYours: false, botId: bot.id })
    const headings = threads => chatSections(inbox(bots, threads, ''), bots.map(bot => ({ bot, depth: 0 })))
        .map(row => row.heading).filter(Boolean)
    const sides = [side(bots[0]), side(bots[1])]
    assert.deepEqual(headings([...sides, own]), ['Bots', 'Side chats', 'Your chats'])
    const waiting = bots.slice(0, 2).map(bot => ({ ...side(bot), isMain: true, attention: { waitingForYou: true } }))
    assert.deepEqual(headings([...waiting, ...sides, own]), ['Needs attention', 'Bots', 'Side chats', 'Your chats'])
})
