import test from 'node:test'
import assert from 'node:assert/strict'
import { joinPage, refreshCursor, rowAfter } from '../src/historyWindow.ts'
import { messagePageLimit } from '../src/view.ts'

const ids = rows => rows.map(row => row.id)

// Answers as the message page route does, and counts every message it hands over.
function conversation(turns, perTurn = 2) {
    const rows = []
    const add = (turn, change = {}) => {
        for (let place = 0; place < perTurn; place++) rows.push({
            id: turn + '-' + place, runId: 'run-' + turn, role: place ? 'assistant' : 'user', text: 'Sample ' + turn, ...change,
        })
    }
    for (let turn = 0; turn < turns; turn++) add(turn)
    const server = {
        rows, add, read: [],
        page({ before, from, around } = {}) {
            const anchor = before ?? from ?? around
            const at = anchor ? rows.findIndex(row => row.id === anchor) : rows.length
            if (at < 0) throw Object.assign(new Error('Not found'), { status: 404 })
            let start = from ? at : Math.max(0, around ? at : at - messagePageLimit)
            while (!from && start && rows[start].role !== 'user') start--
            const page = rows.slice(start, before ? at : undefined).map(row => ({ ...row }))
            server.read.push(page.length)
            return page
        },
    }
    return server
}
function refresh(server, held, below) {
    const cursor = refreshCursor(held, messagePageLimit, below)
    return joinPage(held, server.page(cursor), cursor.before)
}

test('after an old link every refresh reads one page and loses nothing', () => {
    const server = conversation(1500)
    let held = joinPage([], server.page({ around: '20-0' }))
    assert.equal(server.read.pop(), 2960)
    for (let turn = 1500; turn < 1510; turn++) {
        server.add(turn)
        held = refresh(server, held)
    }
    assert.equal(server.read.length, 10)
    assert.ok(server.read.every(count => count <= messagePageLimit + 2), String(server.read))
    assert.deepEqual(ids(held), ids(server.rows.slice(40)))
})

test('a refresh brings in changes to the last page', () => {
    const server = conversation(200)
    let held = server.page({ around: '3-0' })
    server.rows.splice(server.rows.findIndex(row => row.id === '195-0'), 2)
    server.rows.at(-1).text = 'Changed'
    held = refresh(server, held)
    assert.equal(held.at(-1).text, 'Changed')
    assert.deepEqual(ids(held), ids(server.rows.slice(6)))
})

test('a run is read whole, and rows without a place are not asked for', () => {
    const rows = conversation(40, 7).rows
    const { from } = refreshCursor(rows, messagePageLimit)
    assert.equal(from, '32-0')
    assert.equal(refreshCursor([...rows, { id: 'queued', pending: true, role: 'user' }], messagePageLimit).from, '32-0')
    assert.equal(refreshCursor(rows.slice(0, 10), messagePageLimit).from, '0-0')
    assert.equal(refreshCursor([], messagePageLimit).from, undefined)
})

test('a change to an old row reads the page that holds it', () => {
    const server = conversation(1000)
    const held = server.page({ around: '10-0' })
    server.read = []
    const old = server.rows.find(row => row.id === '400-0')
    old.text = 'Changed'
    const below = rowAfter(held, old.id)
    assert.equal(below, '400-1')
    const next = refresh(server, held, below)
    assert.ok(server.read[0] <= messagePageLimit + 1)
    assert.equal(next.find(row => row.id === old.id).text, 'Changed')
    assert.deepEqual(ids(next), ids(held))
    assert.equal(refreshCursor(held, messagePageLimit, rowAfter(held, '999-0')).before, undefined)
    assert.equal(rowAfter(held, held.at(-1).id), undefined)
})

test('a turn put back above everything held comes back too', () => {
    const server = conversation(100)
    const held = server.page({ around: '51-0' })
    const next = refresh(server, held, held[0].id)
    assert.ok(ids(next).includes('50-0'))
    assert.deepEqual(ids(next).slice(-held.length), ids(held))
})

test('earlier messages go above, and a page with a gap replaces what was held', () => {
    const server = conversation(100)
    const held = server.page()
    const before = held[0].id
    const wider = joinPage(held, server.page({ before }), before)
    assert.deepEqual(ids(wider), ids(server.rows.slice(-100)))
    assert.deepEqual(joinPage(server.rows.slice(0, 20), held), held)
    // An older page read again keeps the rows found above it.
    const older = server.rows.slice(40, 140)
    assert.deepEqual(ids(joinPage(older, server.page({ before: server.rows[140].id }), server.rows[140].id)), ids(older))
})
