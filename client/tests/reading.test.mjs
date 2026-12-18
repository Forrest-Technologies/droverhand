import { test } from 'node:test'
import assert from 'node:assert/strict'
import { remember, canRestore, isNearEnd, refreshOnReturn } from '../src/reading.ts'
test('returning to a thread restores a position only for a matching page and layout', () => {
    const places = new Map()
    const mark = { first: 'a', offset: 255, width: 360, cursors: [undefined, 'b'] }
    remember(places, 'one', mark)
    assert.equal(places.get('one'), mark)
    assert.ok(canRestore(mark, 'a', 360))
    assert.ok(!canRestore(mark, 'other', 360))
    assert.ok(!canRestore(mark, 'a', 702))
    remember(places, 'one', undefined)
    assert.equal(places.size, 0)
    for (let i = 0; i < 25; i++) remember(places, String(i), mark)
    assert.equal(places.size, 24)
    assert.equal(places.has('0'), false)
})
test('follow the latest only near the end, including an iOS bounce', () => {
    assert.ok(isNearEnd(460, 500, -60))
    assert.ok(isNearEnd(1000, 500, 450))
    assert.ok(isNearEnd(1000, 500, 575))
    assert.ok(!isNearEnd(1000, 500, 390))
    assert.ok(!isNearEnd(50, 0, 0))
})
test('foreground refresh skips transient interruptions, startup, and in-flight sends', () => {
    assert.ok(refreshOnReturn('background', 'active', true, false))
    assert.ok(!refreshOnReturn('inactive', 'active', true, false))
    assert.ok(!refreshOnReturn('background', 'active', false, false))
    assert.ok(!refreshOnReturn('background', 'active', true, true))
})

import { typingLayout } from '../src/reading.ts'
test('the cover makes room for the transcript without shrinking touch controls', () => {
    assert.deepEqual(typingLayout(594, 236, false, 1), { short: true, inline: true, maxHeight: 52 })
    assert.deepEqual(typingLayout(382, 375, false, 1), { short: true, inline: false, maxHeight: 72 })
    assert.equal(typingLayout(669, 451, false, 1).inline, false)
    assert.equal(typingLayout(360, 380, true, 1).inline, false)
    assert.equal(typingLayout(520, 260, true, 1.8).inline, false)
    assert.equal(typingLayout(590, 260, true, 1).inline, true)
    assert.equal(typingLayout(320, 330, false, 1).inline, false)
})

import { anchorAt, restoreAnchor } from '../src/reading.ts'
test('a reader stays in the same message as rows wrap, including space between rows', () => {
    const rows = new Map([
        ['b', { y: 210, height: 300 }],
        ['a', { y: 0, height: 200 }],
    ])
    const midway = anchorAt(rows, 360)
    assert.deepEqual(midway, { id: 'b', progress: 0.5 })
    assert.equal(restoreAnchor(midway, { y: 110, height: 140 }), 180)
    assert.equal(restoreAnchor(midway, rows.get('b')), 360)
    const gap = anchorAt(rows, 207)
    assert.deepEqual(gap, { id: 'b', progress: -3 })
    assert.equal(restoreAnchor(gap, { y: 110, height: 140 }), 107)
    assert.equal(anchorAt(rows, 510), undefined)
})
import { replyRest } from '../src/reading.ts'
test('matches ReplyViewport for a short reply, an overflowing reply, earlier work and explicit follow', () => {
    assert.deepEqual(replyRest(4000, 4300, 4000, false), { forget: false, rest: undefined })
    assert.equal(replyRest(4000, 4300, 4500, false).rest, 4300)
    assert.deepEqual(replyRest(4000, 3600, 4050, false), { forget: true, rest: undefined })
    assert.equal(replyRest(4000, 4300, 4500, true).rest, undefined)
})
