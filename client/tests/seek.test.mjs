import test from 'node:test'
import assert from 'node:assert/strict'
import { createSeek } from '../src/seek.ts'

function list() {
    const frames = [], scrolled = [], at = { current: 0 }
    const seek = createSeek(at, run => frames.push(run), offset => scrolled.push(offset))
    return { at, seek, scrolled, draw: () => frames.splice(0).forEach(run => run()) }
}

test('a late scroll event does not take a long reply back to the old bottom', () => {
    const { at, seek, scrolled, draw } = list()
    seek.heard(6410, false)
    seek.to(7026)
    seek.heard(6410, false)
    assert.equal(at.current, 7026)
    draw()
    // The message box changes size, and the list keeps its place.
    seek.to(at.current)
    seek.heard(7026, false)
    draw()
    assert.deepEqual(scrolled, [7026, 7026])
})

test('a person’s own scrolling counts at once, and any scrolling counts after the move', () => {
    const { at, seek, draw } = list()
    seek.to(500)
    seek.heard(320, true)
    assert.equal(at.current, 320)
    draw()
    seek.heard(-4, false)
    assert.equal(at.current, 0)
})
