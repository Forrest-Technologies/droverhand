import test from 'node:test'
import assert from 'node:assert/strict'
import { alertFor, sendAlert } from '../src/appAlerts.ts'

const quiet = { waitingForYou: false, hasNew: false, failed: false }
const chat = (attention, more) => ({ id: 't1', botId: 'b1', attention: { ...quiet, ...attention }, ...more })
const ended = [{ kind: 'run.finished', threadId: 't1' }]
const waiting = [{ kind: 'approval.waiting', threadId: 't1' }]

test('a new reply, a failure and a waiting approval each give one notice', () => {
    assert.deepEqual(alertFor(ended, [chat()], [chat({ hasNew: true })]), { bot: 'b1', kind: 'finished' })
    assert.deepEqual(alertFor(ended, [chat()], [chat({ failed: true })]), { bot: 'b1', kind: 'failed' })
    assert.deepEqual(alertFor(waiting, [chat()], [chat({ waitingForYou: true })]), { bot: 'b1', kind: 'waiting' })
    // The open chat can already be read.
    assert.equal(alertFor(ended, [chat()], [chat()], 't1').kind, 'finished')
})

test('an approval comes before a finished run in one burst', () => {
    const other = { ...chat({ waitingForYou: true }), id: 't2', botId: 'b2' }
    assert.equal(alertFor([...ended, { kind: 'approval.waiting', threadId: 't2' }], [chat()], [chat({ hasNew: true }), other]).bot, 'b2')
})

test('stopped runs, helper runs, waiting on a helper and old news stay quiet', () => {
    assert.equal(alertFor(ended, [chat()], [chat()]), undefined)
    assert.equal(alertFor([{ kind: 'run.finished', threadId: 'hidden' }], [chat()], [chat()]), undefined)
    assert.equal(alertFor(ended, [chat()], [chat({ hasNew: true }, { activeRunId: 'r1' })]), undefined)
    assert.equal(alertFor(waiting, [chat()], [chat({}, { activeRunId: 'r1' })]), undefined)
    assert.equal(alertFor(waiting, [chat({ waitingForYou: true })], [chat({ waitingForYou: true })]), undefined)
    assert.equal(alertFor([{ kind: 'thread.changed', threadId: 't2' }], [], [chat({ waitingForYou: true })]), undefined)
})

test('a reconnection reports only what changed while it was away', () => {
    const again = [{ kind: 'reconnected' }]
    assert.equal(alertFor(again, [chat()], [chat({ waitingForYou: true })]).kind, 'waiting')
    assert.equal(alertFor(again, [chat()], [chat({ hasNew: true })]).kind, 'finished')
    assert.equal(alertFor(again, [chat({ hasNew: true })], [chat({ hasNew: true })]), undefined)
})

test('a muted bot stays quiet and the notice names only the bot', async () => {
    const shown = []
    const send = (notifies) => sendAlert(async () => ({ notifies }), (...words) => shown.push(words),
        { bot: 'b1', kind: 'waiting' }, [{ id: 'b1', name: 'Rowan' }])
    await send(false)
    await send(true)
    assert.deepEqual(shown, [['Rowan needs your approval', 'Open DroverHand to answer.']])
})
