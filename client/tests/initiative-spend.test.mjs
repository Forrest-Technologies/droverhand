import assert from 'node:assert/strict'
import test from 'node:test'
import { spendWords } from '../src/initiativeSpend.ts'

const quiet = { cost: 0, currency: 'USD', tokens: 0, unpriced: false, zeroCost: false }
const say = (spend, dailyBudget, limitedUntil = null, budgetStopReason) =>
    spendWords({ spend: { ...quiet, ...spend }, dailyBudget, limitedUntil, budgetStopReason }, (moment) => {
        assert.equal(moment, again)
        return 'Jan 5, 12:00 AM'
    })
const five = { cost: 5, tokens: null }
const none = { cost: null, tokens: null }
const again = '2027-01-05T00:00:00Z'
const mixed = { cost: 2, currency: 'USD', costByCurrency: { USD: 2, EUR: 1 } }
const reached = 'You’ve reached today’s limit. Background work starts again Jan 5, 12:00 AM.'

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

test('a cost limit uses the single currency reported for the day', () => {
    assert.deepEqual(say({ cost: 4.99, currency: 'EUR' }, five), {
        limit: 'Daily limit: EUR 5.00',
        used: 'Used today: EUR 4.99',
        note: '',
    })
    assert.deepEqual(say({ cost: 5, currency: 'EUR' }, five, again, 'limit'), {
        limit: 'Daily limit: EUR 5.00',
        used: 'Used today: EUR 5.00',
        note: reached,
    })
})

test('a currency mismatch pause lists subtotals and explains the comparison and reset', () => {
    const words = say(mixed, five, again, 'currency_mismatch')
    assert.equal(words.limit, 'Daily cost limit: 5.00')
    assert.equal(words.used, 'Used today: EUR 1.00, USD 2.00')
    assert.match(words.note, /paused until Jan 5, 12:00 AM because today’s charges use multiple currencies/)
    assert.match(words.note, /can’t be compared with the cost limit/)
    assert.equal(say(mixed, five).note, '')
    assert.equal(say({ cost: 2 }, five, again, 'currency_mismatch').used, 'Recorded subtotal: USD 2.00')
})

test('mixed charges keep token usage and the no-limit choice', () => {
    assert.deepEqual(say({ ...mixed, tokens: 240 }, { cost: null, tokens: 241 }), {
        limit: 'Daily limit: 241 tokens',
        used: 'Used today: 240 tokens',
        note: '',
    })
    assert.equal(say({ ...mixed, tokens: 241, unpriced: true }, { cost: null, tokens: 241 }, again, 'limit').note, reached)
    assert.deepEqual(say(mixed, none), {
        limit: 'No daily limit',
        used: 'Used today: EUR 1.00, USD 2.00',
        note: '',
    })
})

test('a reached limit says when background work starts again', () => {
    assert.equal(say({ cost: 5 }, five, again).note, reached)
    assert.equal(say({ tokens: 10, unpriced: true }, { cost: null, tokens: 10 }, again).note, reached)
    assert.equal(say({ cost: 6, unpriced: true }, five, again).note, reached)
})

test('a call without a known price is named as the reason', () => {
    assert.match(say({ cost: 0.1, unpriced: true }, five, again).note, /because a model used today has no known price/)
    assert.match(say({ cost: 0.1, unpriced: true }, none).note, /doesn’t include models with no known price/)
})

test('an unpriced call can pause a cost limit even when a priced subtotal exceeds it', () => {
    const spend = { cost: 6, currency: 'EUR', costByCurrency: { EUR: 6, GBP: 1 }, unpriced: true }
    assert.match(say(spend, five, again, 'limit').note, /because a model used today has no known price/)
    // The server only shows the token limit when a deployment cost cap also applies.
    assert.equal(
        say({ ...spend, tokens: 240 }, { cost: null, tokens: 241 }, again, 'limit').note,
        'Background work is paused until Jan 5, 12:00 AM because a model used today has no known price.',
    )
})

test('calls through a plan are said to count as nothing', () => {
    assert.match(say({ zeroCost: true }, five).note, /count as 0/)
})
