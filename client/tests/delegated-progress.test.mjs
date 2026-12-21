import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { workLabel, workOutcome } from '../src/delegatedProgress.ts'

const target = { run: randomUUID(), bot: randomUUID(), thread: randomUUID() }
const source = { run: randomUUID(), call: randomUUID() }
const selection = { source, target, outcome: 'running' }
const tool = { toolCallId: source.call, handoff: { target, outcome: 'stopped' } }
const message = { runId: source.run, handoffs: [{ source, bot: target.bot, outcome: 'failed' }] }

test('live results follow the exact child and survive replacement by parent history', () => {
    const outcome = workOutcome(selection, source.run, { tools: [tool] }, [message])
    assert.equal(outcome, 'stopped')
    assert.equal(workOutcome({ ...selection, outcome }, undefined, undefined, [message]), 'stopped')
    for (const key of ['run', 'thread', 'bot']) {
        const handoff = { ...tool.handoff, target: { ...target, [key]: randomUUID() } }
        assert.equal(workOutcome(selection, source.run, { tools: [{ ...tool, handoff }] }, []), 'running')
    }
    const sibling = { ...tool, toolCallId: randomUUID() }
    assert.equal(workOutcome(selection, source.run, { tools: [sibling] }, []), 'running')
})

test('an ended parent without a matching result does not imply a successful child', () => {
    assert.equal(workOutcome(selection, undefined, undefined, [message]), 'failed')
    for (const row of [{ ...message, withheld: true }, { ...message, runId: randomUUID() },
        { ...message, handoffs: [{ source, bot: randomUUID(), outcome: 'done' }] }])
        assert.equal(workOutcome(selection, undefined, undefined, [row]), 'unknown')
    assert.equal(workOutcome(selection, randomUUID(), undefined, []), 'unknown')
    assert.deepEqual(['done', 'failed', 'stopped', 'waiting', 'running', 'other'].map(workLabel),
        ['Replied', 'Failed', 'Stopped', 'Waiting', 'Working', 'Outcome unknown'])
})
