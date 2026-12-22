import test from 'node:test'
import assert from 'node:assert/strict'
import { timestamp } from '../src/timestamp.ts'

test('messages show a local 12-hour clock and elapsed time without a date today', () => {
    const local = (hour, minute) => new Date(2026, 11, 18, hour, minute)
    const now = local(15, 9).getTime()
    assert.equal(timestamp(local(15, 4).toISOString(), now), '3:04 PM (5 minutes ago)')
    assert.equal(timestamp(local(12, 0).toISOString(), now), '12:00 PM (3 hours ago)')
    assert.equal(timestamp(local(0, 5).toISOString(), now), '12:05 AM (15 hours ago)')
    assert.equal(timestamp(local(15, 9).toISOString(), now), '3:09 PM (just now)')
    assert.equal(timestamp(local(15, 10).toISOString(), now), '3:10 PM')
    assert.equal(timestamp('invalid', now), '')
})

test('the local date appears at midnight, with the year when needed', () => {
    const sent = new Date(2026, 11, 30, 23, 59).toISOString()
    assert.equal(timestamp(sent, new Date(2026, 11, 31).getTime()), 'Dec 30 at 11:59 PM (1 minute ago)')
    assert.equal(timestamp(sent, new Date(2027, 0, 1).getTime()), 'Dec 30, 2026 at 11:59 PM (1 day ago)')
})
