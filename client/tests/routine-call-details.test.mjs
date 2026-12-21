import assert from 'node:assert/strict'
import test from 'node:test'
import { callLimit, callUsage, deliveryOutcome } from '../src/routineCallDetails.ts'
import { changeDraft, draftProblem, saveWrite, startEdit } from '../src/routineDraft.ts'

test('only started and queued calls consume the allowance, with UTC rollover', () => {
    const routine = { callsToday: 17, callsStartedToday: 2, callsADayCap: 3, callsDay: '2026-12-20' }
    const today = new Date('2026-12-20T23:59:59Z')
    assert.deepEqual(callUsage(routine, today), { label: '2 of 3 calls today', reached: false })
    assert.equal(callUsage({ ...routine, callsADayCap: 1 }, today).reached, true)
    assert.equal(callUsage({ ...routine, callsADayCap: 2 }, today).reached, true)
    assert.deepEqual(callUsage({ ...routine, callsADayCap: null }, today), {
        label: '2 calls today',
        reached: false,
    })
    assert.deepEqual(callUsage(routine, new Date('2026-12-21T00:00:00Z')), {
        label: '0 of 3 calls today',
        reached: false,
    })
    assert.equal(callUsage({}, today), null)
})

test('call limits distinguish inheritance from invalid input', () => {
    assert.equal(callLimit(''), null)
    assert.equal(callLimit('23'), 23)
    for (const value of [' ', '0', '1.2', '-5', '0xff', '2e3', '2147483648'])
        assert.equal(callLimit(value), undefined)
})

test('a previously lower effective limit does not block raising a routine within the deployment limit', () => {
    const draft = startEdit(
        {
            ownerUserId: 'maker',
            trigger: 'call',
            prompt: 'Sample',
            enabled: true,
            threadMode: 'same_thread',
            maxCallsPerDay: 2,
            callsADayCap: 2,
        },
        { userId: 'maker', role: 'admin' },
    )
    const raised = changeDraft(draft, { maxCallsPerDay: 4 })
    assert.equal(saveWrite(raised, { allowCalls: true, callsADayCap: null }).maxCallsPerDay, 4)
    assert.ok(draftProblem(raised, { allowCalls: true, callsADayCap: 3 }))
    assert.equal(draftProblem(draft, { allowCalls: true, callsADayCap: 1 }), null)
})

test('delivery outcomes distinguish accepted work awaiting a run, repeats and limits', () => {
    assert.equal(deliveryOutcome('started', 'run'), 'Started')
    assert.equal(deliveryOutcome('started', null), 'Queued')
    assert.equal(deliveryOutcome('rate_limited', null), 'Rate limited')
    assert.equal(deliveryOutcome('capped', null), 'Over the daily limit')
    assert.equal(deliveryOutcome('repeated', null), 'Repeated')
    assert.equal(deliveryOutcome('refused', null), 'Refused')
    assert.equal(deliveryOutcome('filtered', null), 'Filtered')
    assert.equal(deliveryOutcome('other', null), 'Unknown outcome')
})
