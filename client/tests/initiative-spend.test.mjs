import assert from 'node:assert/strict'
import test from 'node:test'
import { spendWords } from '../src/initiativeSpend.ts'

const quiet = { cost: 0, currency: 'USD', tokens: 0, unpriced: false, zeroCost: false }
const say = (spend, dailyBudget, limitedUntil = null) =>
    spendWords({ spend: { ...quiet, ...spend }, dailyBudget, limitedUntil }, () => 'Jan 5, 12:00 AM')
const five = { cost: 5, tokens: null }
const none = { cost: null, tokens: null }
const again = '2027-01-05T00:00:00Z'

test('the limit and what was used today are both said', () => {
    assert.deepEqual(say({ cost: 0.42 }, five), {
        limit: 'Daily limit: USD 5.00',
        used: 'Used today: USD 0.42',
        note: '',
    })
    assert.equal(say({ cost: 0.42 }, none).limit, 'No daily limit')
    const tokens = say({ cost: 0.42, tokens: 1234 }, { cost: null, tokens: 5000 })
    assert.equal(tokens.limit, 'Daily limit: 5,000 tokens')
    assert.equal(tokens.used, 'Used today: 1,234 tokens')
})

test('a reached limit says when background work starts again', () => {
    const reached = 'You’ve reached today’s limit. Background work starts again Jan 5, 12:00 AM.'
    assert.equal(say({ cost: 5 }, five, again).note, reached)
    assert.equal(say({ tokens: 10, unpriced: true }, { cost: null, tokens: 10 }, again).note, reached)
    assert.equal(say({ cost: 6, unpriced: true }, five, again).note, reached)
})

test('a call without a known price is named as the reason', () => {
    assert.match(say({ cost: 0.1, unpriced: true }, five, again).note, /because a model used today has no known price/)
    assert.match(say({ cost: 0.1, unpriced: true }, none).note, /doesn’t include models with no known price/)
})

test('calls through a plan are said to count as nothing', () => {
    assert.match(say({ zeroCost: true }, five).note, /count as 0/)
})
