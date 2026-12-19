import test from 'node:test'
import assert from 'node:assert/strict'
import { changes, moveBlock } from '../src/instructions.ts'

const a = { id: 'a', name: 'A', text: 'First', enabled: false }
const b = { id: 'b', name: 'B', text: 'Second', enabled: true }
const before = { blocks: [a, b], defaultStyle: 'Concise' }
test('changing or clearing space style never replaces the instruction list', () => {
    assert.deepEqual(changes(before, { ...before, defaultStyle: '' }), { defaultStyle: '' })
    assert.deepEqual(changes(before, structuredClone(before)), {})
})
test('a block edit includes disabled neighbors in order and never sets the default style', () => {
    const added = { ...b, id: null }
    const blocks = [a, { ...b, enabled: false }, added]
    assert.deepEqual(changes(before, { ...before, blocks }), { blocks })
    assert.deepEqual(changes(before, { ...before, blocks: [] }), { blocks: [] })
})
test('moving a block respects the list ends and keeps the original snapshot', () => {
    const list = before.blocks
    assert.deepEqual(moveBlock(list, 1, -1), [b, a])
    assert.deepEqual(moveBlock(list, 0, 1), [b, a])
    assert.equal(moveBlock(list, 0, -1), list)
    assert.equal(moveBlock(list, 1, 1), list)
    assert.deepEqual(list, [a, b])
})
