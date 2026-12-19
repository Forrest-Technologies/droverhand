import { test } from 'node:test'
import assert from 'node:assert/strict'
import { botLevels, initial, editable } from '../src/approvals.ts'
const levels = ['writes', 'risky', 'never'].map((value) => ({ value, allowed: value !== 'never' }))
const policy = { level: 'writes', inForce: 'writes', levels, locked: false }
test('only managers can save changes, including a lock-only change', () => {
    const choice = initial(policy)
    assert.equal(editable(policy, choice, true), false)
    assert.equal(editable(policy, { ...choice, locked: true }, true), true)
    assert.equal(editable(policy, { ...choice, locked: true }, false), false)
    assert.equal(editable(policy, { ...choice, level: 'never' }, true), false)
})
test('server restrictions and a space lock narrow bot options', () => {
    assert.deepEqual(botLevels(policy), levels.slice(0, 2))
    assert.deepEqual(botLevels({ ...policy, locked: true }), levels.slice(0, 1))
    assert.deepEqual(botLevels({ ...policy, locked: true, inForce: 'unknown' }), [])
})
test('show the effective fallback when the saved value is no longer permitted', () => {
    const stricter = { ...policy, level: 'never', inForce: 'risky' }
    assert.deepEqual(initial(stricter), { level: 'risky', locked: false })
})
