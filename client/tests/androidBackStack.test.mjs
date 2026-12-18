import test from 'node:test'
import assert from 'node:assert/strict'
import { createBackStack } from '../src/androidBackStack.ts'

test('back stack dispatches innermost handler first and yields to Android when empty', () => {
    const depths = []
    const order = []
    const stack = createBackStack((depth) => depths.push(depth))

    assert.equal(stack.dispatch(), false)
    assert.equal(stack.size(), 0)

    const popOuter = stack.push(() => order.push('outer'))
    const popInner = stack.push(() => order.push('inner'))

    assert.equal(stack.size(), 2)
    assert.equal(stack.dispatch(), true)
    assert.deepEqual(order, ['inner'])

    popInner()
    // Calling cleanup twice is a safe no-op.
    popInner()
    assert.equal(stack.size(), 1)
    assert.equal(stack.dispatch(), true)
    assert.deepEqual(order, ['inner', 'outer'])

    popOuter()
    assert.equal(stack.size(), 0)
    assert.equal(stack.dispatch(), false)
    assert.deepEqual(depths, [1, 2, 1, 0])
})
