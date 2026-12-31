import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { exchangeTitle, liveExchanges } from '../src/botExchanges.ts'
import { workOutcome } from '../src/delegatedProgress.ts'
import { activityOf, applyRunEvent, liveRun, projectHistory } from '../src/view.ts'

const thread = { id: randomUUID(), botId: randomUUID(), isMain: true }
const principal = randomUUID()
const run = randomUUID()
const createdAt = new Date(0).toISOString()
function question() {
    const id = randomUUID()
    return { id, createdAt, parentRunId: run, childRunId: id, delegationThreadId: randomUUID(),
        fromBotId: thread.botId, toBotId: randomUUID(), toolCallId: randomUUID(), afterPosition: 1,
        peerName: 'Scout', text: 'Which trail?', incoming: false, reply: false, outcome: 'done', cut: false }
}
const answer = q => ({ ...q, id: q.toolCallId, text: 'River path', reply: true, afterPosition: 2 })
const row = (position, parts) => ({ id: randomUUID(), threadId: thread.id, runId: run, createdAt,
    position, role: 'assistant', parts, runPrincipalUserId: principal })
const project = (exchanges, messages = []) => projectHistory(thread, { exchanges, messages }, principal).messages

test('stored exchanges keep intervening messages, pending sends and unrelated tools in place', () => {
    const q = question()
    const rows = project([q, q, answer(q)], [
        row(1, [{ kind: 'tool_call', toolCallId: q.toolCallId, toolName: 'delegate', separateRequest: true },
            { kind: 'tool_call', toolCallId: randomUUID(), toolName: 'other' }]),
        row(2, [{ kind: 'text', text: 'Checking the weather.' }]),
        row(null, [{ kind: 'text', text: 'Queued' }]),
    ])
    assert.deepEqual(rows.map(m => m.handoffs?.[0].step ?? m.text), ['', 'request', 'Checking the weather.', 'reply', 'Queued'])
    assert.deepEqual(rows[0].tools, ['other'])
    assert.deepEqual(rows[0].toolCalls.map(call => call.name), ['other'])
    assert.equal(rows[1].handoffs[0].task, q.text)
    assert.equal(rows[3].handoffs[0].answer, 'River path')
    assert.deepEqual([rows[1], rows[3]].map(r => exchangeTitle(r.handoffs[0], 'Scout')), ['Asked Scout', 'Scout replied'])
    for (const bad of [{ fromBotId: randomUUID() }, { delegationThreadId: thread.id }, { incoming: true }, { id: randomUUID() }])
        assert.throws(() => project([{ ...q, ...bad }]), /exchange/)
})

test('the target shows its stored answer once and follows the child even without a root run', () => {
    const q = { ...question(), incoming: true, fromBotId: randomUUID(), toBotId: thread.botId, afterPosition: 0 }
    const handoff = { ...q, fromBotName: 'Scout', task: q.text, answer: 'River path' }
    const [first, last] = project([q], [row(1, [{ kind: 'handoff', separateRequest: true, handoff },
        { kind: 'text', text: 'Scout asked: Which trail?\nDone.\nAnswer: River path' }])])
    const ask = first.handoffs[0], reply = last.handoffs[0]
    assert.deepEqual([ask, reply].map(i => exchangeTitle(i, 'Scout')), ['Scout asked', 'Replied to Scout'])
    assert.equal(last.text + reply.task, '')
    assert.equal(reply.answer, 'River path')
    for (const outcome of ['running', 'waiting'])
        assert.equal(workOutcome({ ...ask, outcome }, undefined, undefined, [first, last]), 'done')
    assert.equal(exchangeTitle({ ...reply, outcome: 'failed' }, 'Scout'), 'Couldn’t reply to Scout')
    assert.equal(exchangeTitle({ ...reply, outcome: 'stopped' }, 'Scout'), 'Stopped work for Scout')
})

test('overlapping calls keep event order across replay and partial history reads', () => {
    const live = liveRun(), a = question(), b = question()
    const event = (seq, type, q, data) => ({ runId: run, type, seq, createdAt, data: JSON.stringify({
        toolCallId: q.toolCallId, childRunId: q.id, childBotId: q.toBotId, childThreadId: q.delegationThreadId, ...data }) })
    for (const [q, toolName, seq] of [[a, 'message_bot', 1], [b, 'delegate', 3]]) {
        applyRunEvent(live, event(seq, 'tool.requested', q, { toolName,
            arguments: JSON.stringify({ bot_id: q.toBotId, task: q.text }) }), run)
        applyRunEvent(live, event(seq + 1, 'delegation.started', q), run)
    }
    const finish = event(5, 'delegation.completed', b, { outcome: 'completed', summary: 'River path' })
    applyRunEvent(live, finish, run)
    assert.equal(applyRunEvent(live, finish, run), 'duplicate')
    applyRunEvent(live, event(6, 'delegation.completed', a, { outcome: 'cancelled' }), run)
    const seqs = rows => liveExchanges(run, activityOf(live).tools, project(rows)).map(r => r.seq)
    assert.deepEqual(seqs([]), [2, 4, 5, 6])
    assert.deepEqual(seqs([a, b]), [5, 6])
    assert.deepEqual(seqs([a, b, answer(b), answer(a)]), [])
})
