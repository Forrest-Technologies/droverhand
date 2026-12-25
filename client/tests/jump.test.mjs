import assert from 'node:assert/strict'
import test from 'node:test'
import { destinations, jumpGroups } from '../src/jumpSearch.ts'
import { createFindShortcuts, findCommand } from '../src/findShortcuts.ts'
import { readScreen, settingsPath } from '../src/screenRoutes.ts'

const bots = [
    { id: '1', name: 'Offshore', handle: 'coast', status: 'active' },
    { id: '2', name: 'River Shore', handle: 'bank', status: 'paused' },
    { id: '3', name: 'Shore survey', handle: 'mapping', status: 'active' },
]
const chats = ['Shore visit', 'Shore report', 'Lower shore'].map((title, i) => ({
    title, id: String(i), botId: '2', isMain: false, lastActivityAt: '2026-12-2' + i + 'T10:00:00Z',
}))
const rows = destinations(bots, chats, true)
const matching = input => jumpGroups(rows, input, []).flatMap(group => group.items.map(row => row.title))

test('Jump ranks whole names, word prefixes and substrings, with newer chats first within a rank', () => {
    assert.deepEqual(matching(' SHORE '), ['Shore survey', 'River Shore', 'Offshore', 'Shore report', 'Shore visit', 'Lower shore'])
    assert.deepEqual(matching('sUr sHo'), ['Shore survey'])
    assert.deepEqual(matching('RiVer survey'), [])
    assert.deepEqual(matching('bank'), ['River Shore'])
    assert.deepEqual(matching('daRk theme'), ['Appearance'])
    assert.deepEqual(rows.filter(row => row.title === 'Skills').map(row => row.place), [{ kind: 'screen', tab: 'Skills' }])
    assert.deepEqual(matching('passw'), ['Change password'])
})

test('Only current places can be recent and the main chat appears just once as its bot', () => {
    const available = destinations([bots[0]], [...chats, { id: 'main', botId: '1', isMain: true }], false)
    const [recent, screens] = jumpGroups(available, '', ['bot:2', 'chat:0', 'bot:1', 'Crew', 'setting:Status'])
    assert.deepEqual(recent.items.map(row => row.title), ['Offshore', 'Crew'])
    assert.ok(!screens.items.some(row => row.title === 'Crew'))
    assert.deepEqual(jumpGroups(available, 'shore', []).map(group => group.name), ['Bots'])
    assert.ok(!available.some(row => ['Status', 'Rules for all bots'].includes(row.title)))
    assert.ok(rows.some(row => row.title === 'Status'))
    assert.ok(rows.some(row => row.title === 'Rules for all bots'))
})

test('Each setting opens a known route with no query or user input in its address', () => {
    for (const { place } of rows) {
        if (place.kind !== 'setting') continue
        assert.deepEqual(readScreen(settingsPath(place.panel)), { tab: 'Settings', panel: place.panel })
    }
})

test('Jump only takes its shortcut while the workspace is listening', () => {
    const router = createFindShortcuts()
    let opened = 0
    assert.equal(router.run('jump'), false)
    const stop = router.jump(() => opened++)
    for (const key of [{ key: 'k', ctrlKey: true }, { key: 'K', metaKey: true }])
        assert.ok(router.run(findCommand(key, false)))
    for (const extra of [{ altKey: true }, { shiftKey: true }, { isComposing: true }, { ctrlKey: false }])
        assert.equal(findCommand({ key: 'k', ctrlKey: true, ...extra }, true), undefined)
    stop()
    assert.equal(router.run('jump'), false)
    assert.equal(opened, 2)
})

test('Only managers with a confirmed empty crew get the setup destination', () => {
    const setup = (crew, manage) => destinations(crew, [], manage).some(row => row.place.kind === 'setup')
    assert.ok(setup([], true))
    assert.ok(!setup(undefined, true))
    assert.ok(!setup([], false))
    assert.ok(!setup(bots, true))
})
