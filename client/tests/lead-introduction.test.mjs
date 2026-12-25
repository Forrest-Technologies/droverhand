import assert from 'node:assert/strict'
import test from 'node:test'

import { readOutreachCard } from '../src/chatCards.ts'
import { decide } from '../src/conversationDecisions.ts'
import { deviceZone } from '../src/routineSchedule.ts'

const wire = { kind: 'heads_up', state: 'sent', feedback: null, draftThreadId: null, approval: null }
const thread = { id: 'sample-thread', botId: 'sample-bot' }
const message = card => ({ id: 'sample-message', role: 'assistant', outreach: readOutreachCard(card) })

test('only the introduction carries whether initiative is on', () => {
    assert.equal(readOutreachCard(wire).introduction, null)
    assert.deepEqual(readOutreachCard({ ...wire, introduction: { on: true } }).introduction, { on: true })
    assert.throws(() => readOutreachCard({ ...wire, introduction: { on: 'yes' } }))
})

test('turning it off saves the level and leaves every other setting to the save', async () => {
    const calls = []
    const request = async (action, args) => {
        calls.push([action, args])
        return { level: 'off' }
    }
    const result = await decide(request, thread, message({ ...wire, introduction: { on: true } }), {
        action: 'initiativeOff',
    })
    assert.deepEqual(calls, [['setBotInitiative', { timeZone: deviceZone(), changes: { level: 'off' } }]])
    assert.deepEqual(result.outreach.introduction, { on: false })
})

test('a message that is not the introduction cannot turn initiative off', async () => {
    const request = async () => assert.fail('Nothing may be sent')
    for (const card of [wire, { ...wire, introduction: { on: false } }])
        await assert.rejects(decide(request, thread, message(card), { action: 'initiativeOff' }))
})
