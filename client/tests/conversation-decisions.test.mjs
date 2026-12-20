import test from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { applyDecision, decide, outreachFor, refreshDecisions, suggestionFor } from '../src/conversationDecisions.ts'

const thread = { id: randomUUID(), botId: randomUUID() }
const approval = { toolCallId: randomUUID(), state: 'pending', arguments: 'Sample draft' }
const draft = {
    id: randomUUID(), role: 'assistant',
    outreach: { kind: 'draft_ready', state: 'sent', draftThreadId: randomUUID(), approval, feedback: null },
}
const suggestion = { id: randomUUID(), botId: thread.botId, messageId: randomUUID(), status: 'waiting' }
const source = { id: suggestion.messageId, role: 'user', owned: true, suggestion }

test('feedback keeps draft approval and concurrent reactions until fresh history arrives', async () => {
    const request = async (action, args) => {
        assert.equal(action, 'giveOutreachFeedback')
        assert.deepEqual(args, { thread: thread.id, message: draft.id, feedback: 'useful' })
        return { ...draft.outreach, feedback: 'useful', approval: null }
    }
    const result = await decide(request, thread, draft, { action: 'feedback', feedback: 'useful' })
    const reacted = { ...draft, reactions: [{ key: 'sample', count: 1, mine: true }] }
    const next = applyDecision(reacted, draft, result)
    assert.equal(next.outreach.approval, approval)
    assert.equal(next.outreach.feedback, 'useful')
    assert.equal(next.reactions, reacted.reactions)
    const fresh = { ...draft, outreach: { ...draft.outreach, approval: { ...approval, state: 'denied' } } }
    assert.equal(applyDecision(fresh, draft, result), fresh)
    const other = { ...draft, id: randomUUID() }
    assert.equal(applyDecision(other, draft, result), other)
})

test('only a pending draft can use the tool decision and its private side chat', async () => {
    const side = { id: draft.outreach.draftThreadId, botId: thread.botId, isMain: false, isShared: false }
    const calls = []
    const request = async (action, args) => {
        calls.push([action, args])
        if (action === 'thread') return side
    }
    assert.deepEqual(await decide(request, thread, draft, { action: 'open' }), { thread: side })
    const approve = { action: 'approve', approve: false }
    assert.deepEqual(await decide(request, thread, draft, approve), { reload: true })
    for (const state of ['closed', 'approved', 'denied']) {
        const outreach = { ...draft.outreach, approval: { ...approval, state } }
        await assert.rejects(decide(request, thread, { ...draft, outreach }, approve), /changed/)
    }
    for (const patch of [{ id: randomUUID() }, { botId: randomUUID() }, { isMain: true }, { isShared: true }]) {
        await assert.rejects(decide(async () => ({ ...side, ...patch }), thread, draft, { action: 'open' }), /changed/)
    }
    assert.deepEqual(calls, [
        ['thread', { thread: side.id }],
        ['answer', { call: approval.toolCallId, approve: false }],
    ])
})

test('only an open reminder can be dismissed and no write is retried', async () => {
    const open = { ...draft, outreach: { kind: 'open_loop', state: 'sent' } }
    const intent = { action: 'dismiss', stopReminding: true }
    const calls = []
    const request = async (action, args) => {
        calls.push([action, args])
        throw new Error('Sample refusal')
    }
    await assert.rejects(decide(request, thread, open, intent), /Sample refusal/)
    await assert.rejects(decide(request, thread, draft, intent), /changed/)
    await assert.rejects(decide(request, thread, {
        ...open, outreach: { ...open.outreach, state: 'dismissed' },
    }, intent), /changed/)
    assert.equal(outreachFor({ ...open, withheld: true }), undefined)
    assert.deepEqual(calls, [['dismissOutreach', { thread: thread.id, message: open.id, stopReminding: true }]])
})

test('suggestions stay with the author, message and bot, including on delayed replies', async () => {
    for (const patch of [{ id: randomUUID() }, { owned: false }, { withheld: true }, { role: 'assistant' }])
        assert.equal(suggestionFor({ ...source, ...patch }, thread), undefined)
    assert.equal(suggestionFor(source, { ...thread, botId: randomUUID() }), undefined)
    const add = { action: 'add', allBots: false }
    for (const patch of [{ messageId: randomUUID() }, { botId: randomUUID() }, { id: randomUUID() }]) {
        const wrong = async () => ({ ...suggestion, status: 'added', ...patch })
        await assert.rejects(decide(wrong, thread, source, add), /changed/)
    }
    const result = await decide(async () => ({ ...suggestion, status: 'added' }), thread, source, add)
    const closed = { ...source, suggestion: { ...suggestion, status: 'closed' } }
    assert.equal(applyDecision(closed, source, result), closed)
})

test('declining never broadens scope, reconsidering requires a new affirmative choice', async () => {
    const calls = []
    const request = async (action, args) => {
        calls.push([action, args])
        return { ...suggestion, status: args.answer === 'yes' ? 'added' : 'declined', allBots: args.allBots }
    }
    const decline = { action: 'decline' }
    const declined = applyDecision(source, source, await decide(request, thread, source, decline))
    await assert.rejects(decide(request, thread, declined, decline), /changed/)
    const add = { action: 'add', allBots: true }
    const added = applyDecision(declined, declined, await decide(request, thread, declined, add))
    await assert.rejects(decide(request, thread, added, add), /changed/)
    assert.deepEqual(calls, [
        ['answerRuleSuggestion', { suggestion: suggestion.id, answer: 'no', allBots: false }],
        ['answerRuleSuggestion', { suggestion: suggestion.id, answer: 'yes', allBots: true }],
    ])
})

test('a card refresh uses authorized history without replacing newer chat or a queued message', () => {
    const current = { ...source, suggestion: undefined, text: 'Current text' }
    const queued = { id: randomUUID(), pending: true }
    const next = refreshDecisions([current, queued], [{ ...source, text: 'Older text' }])
    assert.equal(next[0].text, current.text)
    assert.equal(next[0].suggestion, suggestion)
    assert.equal(next[1], queued)
    for (const fresh of [{ ...source, owned: false }, { ...source, withheld: true }, { id: source.id }])
        assert.equal(refreshDecisions(next, [fresh])[0].suggestion, undefined)
    assert.equal(refreshDecisions([draft], [])[0].outreach, undefined)
})
