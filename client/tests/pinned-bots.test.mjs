import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { createApiTransport } from '../src/actions.ts'
import { chatList, chatStatus, inbox } from '../src/chatIndex.ts'
import { crewTree } from '../src/crewTree.ts'
import { rosterPins } from '../src/rosterPins.ts'
import { projectBots } from '../src/view.ts'

const first = '2026-12-18T12:00:00Z'
const second = '2026-12-18T12:01:00Z'
const scout = { id: randomUUID(), name: 'Scout', handle: 'scout', status: 'active', model: 'sample', pinnedAt: first }
const planner = { ...scout, id: randomUUID(), name: 'Planner', handle: 'planner', pinnedAt: second, status: 'paused' }
const helper = { ...scout, id: randomUUID(), name: 'Helper', handle: 'helper', pinnedAt: undefined, parentBotId: scout.id }
const main = { id: randomUUID(), botId: scout.id, isMain: true, lastActivityAt: first }
const side = { ...main, id: randomUUID(), isMain: false, title: 'Review', lastActivityAt: second }
const own = { ...side, id: randomUUID(), botId: randomUUID(), isYours: true }

test('pins stay in order as work changes, including a paused bot with no main thread', () => {
    const bots = projectBots([helper, planner, scout])
    const tree = crewTree(bots)
    for (const [change, status] of [
        [{}, undefined],
        [{ activeRunId: randomUUID() }, 'Working'],
        [{ attention: { hasNew: true } }, 'New'],
        [{ attention: { failed: true } }, 'Failed'],
        [{ attention: { waitingForYou: true } }, 'Waiting for you'],
    ]) {
        const chats = [{ ...main, ...change }, side, own]
        const { pins, rows } = chatList(inbox(bots, chats, ''), tree)
        assert.deepEqual(pins.map(r => r.id), [main.id, planner.id])
        assert.deepEqual(pins.map(chatStatus), [status, 'Paused'])
        assert.deepEqual(rows.map(r => r.id), [helper.id, side.id, own.id])
        assert.equal(rows[0].detailText, 'Reports to Scout')
        assert.equal(rows[1].detailText, 'Scout')
        assert.equal(rows[1].depth, 0)
        assert.equal(rows[2].heading, 'Your chats')
        assert.equal(inbox(bots, chats, 'scout').filter(row => row.id === main.id).length, 1)
    }
})

test('pinning leaves a side chat waiting for approval in place and unpinning restores the main row', () => {
    const chats = [main, { ...side, attention: { waitingForYou: true } }]
    for (const pinnedAt of [first, undefined]) {
        const bots = [{ ...scout, pinnedAt }]
        const { pins, rows } = chatList(inbox(bots, chats, ''), crewTree(bots))
        assert.equal(rows[0].heading, 'Needs attention')
        assert.equal(rows[0].id, side.id)
        assert.equal(pins.length, pinnedAt ? 1 : 0)
        assert.deepEqual(rows.slice(1).map(r => r.id), pinnedAt ? [] : [main.id])
    }
})

test('neutral side chats for two pinned bots share a heading after an approval', () => {
    const bots = [planner, scout, helper]
    const approval = { ...main, id: randomUUID(), botId: helper.id, attention: { waitingForYou: true } }
    const other = { ...side, id: randomUUID(), botId: planner.id }
    const { rows } = chatList(inbox(bots, [main, approval, side, other], ''), crewTree(bots))
    assert.deepEqual(rows.map(row => [row.id, row.heading]), [
        [approval.id, 'Needs attention'], [side.id, 'Side chats'], [other.id, undefined],
    ])
})

test('older roster reads cannot reverse a pin or unpin, but a fresh read can', async () => {
    for (const [before, after] of [[undefined, first], [first, undefined]]) {
        const pins = rosterPins()
        const stale = pins.read(Promise.resolve([{ ...scout, pinnedAt: before }]))
        const waiting = await pins.read(Promise.resolve([{ ...scout, pinnedAt: before }]))
        pins.save(scout.id, after)
        assert.equal(pins.apply(await stale)[0].pinnedAt, after)
        assert.equal(pins.apply(waiting.slice())[0].pinnedAt, after)
        const current = await pins.read(Promise.resolve([{ ...scout, pinnedAt: before }]))
        assert.equal(pins.apply(current)[0].pinnedAt, before)
        assert.equal(pins.apply(waiting)[0].pinnedAt, before)
    }
})

test('pin changes use the active space, validate the saved value and surface a refusal', async () => {
    const space = randomUUID(), account = 'member@example.test'
    const args = { space, account, bot: scout.id }
    const writes = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => randomUUID(),
        fetch: async (url, init) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json({
                userId: randomUUID(), email: account, displayName: 'Member',
                spaces: [{ id: space, name: 'Sample', slug: 'sample', kind: 'team', role: 'member' }],
            })
            assert.equal(path, '/api/spaces/' + space + '/bots/' + scout.id + '/pin')
            assert.equal(init.method, 'PUT')
            writes.push(JSON.parse(init.body))
            if (writes.length === 4) return Response.json({}, { status: 403 })
            return Response.json({ pinnedAt: writes.length === 1 ? first : null })
        },
    })
    await request('login', { address: 'https://example.test', email: account, password: randomUUID() })
    assert.equal(await request('setBotPin', { ...args, pinned: true }), first)
    assert.equal(await request('setBotPin', { ...args, pinned: false }), undefined)
    await assert.rejects(request('setBotPin', { ...args, space: randomUUID(), pinned: true }), /another space/)
    await assert.rejects(request('setBotPin', args), /whether to pin/)
    assert.deepEqual(writes, [{ pinned: true }, { pinned: false }])
    await assert.rejects(request('setBotPin', { ...args, pinned: true }), /saved pin/)
    await assert.rejects(request('setBotPin', { ...args, pinned: true }), { status: 403 })
})
