import test from 'node:test'
import assert from 'node:assert/strict'
import { price, runFilter, statusName } from '../src/runActivity.ts'
test('unknown, free, partially priced and very small runs read differently', () => {
    assert.equal(price({ cost: null }, 'USD'), 'Cost unavailable')
    assert.equal(price({ cost: 0 }, 'USD'), 'Cost: 0.00 USD')
    assert.equal(price({ cost: 0.23, leavesOutUnpriced: true }, 'EUR'), 'Partial cost: 0.23 EUR')
    assert.equal(price({ cost: 1, uncountedCurrencies: 'CAD' }, 'USD'), 'Partial cost: 1.00 USD')
    assert.equal(price({ cost: 1e-11 }, 'USD'), 'Cost: <0.00000001 USD')
})
test('waiting for a person requires the caller filter, independent of run status', () => {
    assert.deepEqual(runFilter('Waiting for me'), { waiting: true })
    assert.deepEqual(runFilter('Failed'), { outcome: 'failed' })
    assert.deepEqual(runFilter('All'), {})
    assert.equal(statusName('awaiting_approval'), 'Awaiting approval')
})
