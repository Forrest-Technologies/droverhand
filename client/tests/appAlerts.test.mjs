import test from 'node:test'
import assert from 'node:assert/strict'
import { alertFor } from '../src/appAlerts.ts'

const bots = [{ id: 'b1', name: 'Rowan' }]
const threads = [{ id: 't1', botId: 'b1' }]

test('a burst gives one notice, and an approval comes first', () => {
    assert.deepEqual(
        alertFor([{ kind: 'approval.waiting', threadId: 't1' }, { kind: 'run.finished', threadId: 't1' }], threads, bots),
        ['Rowan needs your approval', 'Open DroverHand to answer.'],
    )
    assert.deepEqual(alertFor([{ kind: 'run.finished', threadId: 't2' }], threads, bots)[0], 'A bot finished')
})

test('other changes stay quiet', () => {
    for (const kind of ['thread.changed', 'thread.seen', 'message.changed', 'reconnected']) {
        assert.equal(alertFor([{ kind, threadId: 't1' }], threads, bots), undefined)
    }
})
