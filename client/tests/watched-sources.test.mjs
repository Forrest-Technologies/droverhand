import assert from 'node:assert/strict'
import test from 'node:test'

import { readOutreachCard } from '../src/chatCards.ts'
import { decide } from '../src/conversationDecisions.ts'
import { deviceZone } from '../src/routineSchedule.ts'

const wire = { kind: 'heads_up', state: 'sent', feedback: null, draftThreadId: null, approval: null }
const thread = { id: 'sample-thread', botId: 'sample-bot' }
const message = watching => ({
    id: 'sample-message',
    role: 'assistant',
    outreach: readOutreachCard({ ...wire, watching }),
})
const never = async () => assert.fail('Nothing may be sent')

test('stopping one source from its card leaves the other as it was', async () => {
    const calls = []
    const request = async (action, args) => {
        calls.push([action, args])
        return { watched: [{ kind: 'calendar', on: true }, { kind: 'mail', on: false }] }
    }
    const both = [{ kind: 'calendar', on: true }, { kind: 'mail', on: true }]
    const result = await decide(request, thread, message(both), { action: 'watch', kind: 'mail', on: false })
    assert.deepEqual(calls, [['watchSource', { timeZone: deviceZone(), kind: 'mail', on: false }]])
    assert.deepEqual(result.outreach.watching, [{ kind: 'calendar', on: true }, { kind: 'mail', on: false }])
})

test('a card answers only for the sources it names', async () => {
    const intent = { action: 'watch', kind: 'mail', on: false }
    await assert.rejects(decide(never, thread, message(null), intent))
    await assert.rejects(decide(never, thread, message([{ kind: 'calendar', on: true }]), intent))
    const request = async () => ({ watched: [{ kind: 'calendar', on: false }, { kind: 'mail', on: true }] })
    const { outreach } = await decide(request, thread, message([{ kind: 'calendar', on: true }]), {
        action: 'watch',
        kind: 'calendar',
        on: false,
    })
    assert.deepEqual(outreach.watching, [{ kind: 'calendar', on: false }])
})
