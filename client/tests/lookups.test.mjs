import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { lookupTitle, pagePlace, readLookup } from '../src/lookups.ts'
import { toolGroups } from '../src/messageReading.ts'
import { activityOf, applyRunEvent, liveRun, projectHistory } from '../src/view.ts'

const thread = { id: randomUUID(), botId: randomUUID(), isMain: true }
const [person, call, runId, base, page, found, change] = Array.from({ length: 7 }, () => randomUUID())
const link = `/knowledge/${base}/${page}`
const at = '2026-12-03T10:00:00+00:00'
const searched = {
    query: 'the invoice layout',
    results: [
        { text: 'We keep the\nlogo on the left.', at, from: 'conversation', said_by: 'person', conversation: null, thread_id: thread.id, message_id: found },
        { text: 'Invoices go out on Fridays.', at, from: 'notes' },
    ],
}
const passages = [{ text: 'We keep the', at, message: { thread: thread.id, id: found } }, { text: 'Invoices go out on Fridays.', at }]
const look = (tool, answer, given) => readLookup(call, tool, JSON.stringify(answer), given)

const message = (role, parts, more) => ({
    id: randomUUID(), threadId: thread.id, runId, role, position: 1, runPrincipalUserId: person, createdAt: at, parts, ...more,
})
const asked = (toolName, given = { query: 'the invoice layout' }) =>
    ({ kind: 'tool_call', toolCallId: call, toolName, arguments: JSON.stringify(given) })
const answered = value => ({ kind: 'tool_result', toolCallId: call, result: JSON.stringify(value), isError: false })
const history = messages => projectHistory(thread, { messages }, person).messages

test('A search of past conversations is one line that opens to its passages', () => {
    const card = look('memory_search', searched)
    assert.equal(lookupTitle(card), 'Searched past conversations for "the invoice layout"')
    assert.deepEqual(card.passages, passages)
    assert.deepEqual(look('memory.search', { query: 'x', results: [] }).passages, [])
    assert.equal(look('memory_search', { error: 'The search took too long.' }, '{"query":"plan"}').problem, 'The search took too long.')
    assert.equal(look('memory_search', { results: Array(30).fill(searched.results[1]) }).passages.length, 20)
})

test('A knowledge tool reads as what it did to which page', () => {
    const title = (tool, answer) => lookupTitle(look(tool, answer))
    const row = { path: 'work/plan', title: 'Plan', link }
    assert.equal(title('knowledge_search', { query: 'plan', results: [row, row] }), 'Found 2 pages for "plan"')
    assert.equal(title('knowledge_search', { query: 'plan', results: [row] }), 'Found 1 page for "plan"')
    assert.equal(title('knowledge_search', { query: 'plan', results: [] }), 'No page found for "plan"')
    assert.equal(title('knowledge_read', row), 'Read Plan')
    assert.equal(title('knowledge_write', { ...row, saved: 'created', change_id: change }), 'Created Plan')
    assert.equal(title('knowledge_write', { ...row, saved: 'changed', change_id: change }), 'Changed Plan')
    assert.equal(title('knowledge.link', { ...row, change_id: change }), 'Linked Plan')
    assert.deepEqual(look('knowledge_write', { ...row, saved: 'created', change_id: change }),
        { toolCallId: call, kind: 'page', verb: 'Created', page: { base, page, title: 'Plan' }, change })
    // Without a change there is nothing to undo, and reading changes nothing.
    assert.equal('change' in look('knowledge_write', { ...row, saved: 'changed', change_id: null }), false)
    assert.equal('change' in look('knowledge_read', { ...row, change_id: change }), false)
})

test('An answer that cannot be read keeps the ordinary tool line', () => {
    for (const [tool, answer] of [['memory_search', '{"results": ['], ['memory_search', '"words"'], ['memory_search', undefined],
        ['knowledge_search', '{}'], ['knowledge_write', '{"error":"That page is gone."}'], ['knowledge_read', '{"title":"Plan"}']])
        assert.equal(readLookup(call, tool, answer), undefined, tool + ' ' + answer)
})

test('Only the address of a page in this app is followed, whatever the bot was told', () => {
    assert.deepEqual(pagePlace(link), { base, page })
    for (const bad of [`https://example.com${link}`, `/${link}`, `/knowledge/${base}`, `/knowledge/${base}/..`,
        `${link}/edit`, `${link}?next=https://example.com`, `/knowledge/${base}/${page.slice(1)}`, `javascript:${link}`, null, 5])
        assert.equal(pagePlace(bad), undefined, String(bad))
    assert.equal(look('knowledge_read', { title: 'Plan', link: 'https://example.com/a' }), undefined)
    // A passage with an id that is not one is shown without a link.
    const card = look('memory_search', { results: [{ text: 'Words', at, thread_id: '../settings', message_id: found }] })
    assert.deepEqual(card.passages, [{ text: 'Words', at }])
})

test('The history of a conversation shows the same line as the live reply', () => {
    const live = liveRun()
    const send = (seq, type, data) => applyRunEvent(live, { seq, type, runId, data: JSON.stringify(data) }, runId)
    send(1, 'tool.requested', { toolCallId: call, toolName: 'memory_search', effect: 'allow', arguments: '{"query":"the invoice layout"}' })
    send(2, 'tool.started', { toolCallId: call })
    assert.equal(activityOf(live).tools[0].lookup, undefined)
    send(3, 'tool.completed', { toolCallId: call, outcome: 'completed', isError: false, preview: JSON.stringify(searched) })
    const [shown] = history([message('assistant', [asked('memory_search')]), message('tool', [answered(searched)])])
    assert.deepEqual(shown.lookups, [activityOf(live).tools[0].lookup])
    assert.deepEqual(shown.tools, [])
    assert.deepEqual(shown.lookups[0].passages, passages)
})

test('Words that were withheld, and the answer of another run, are never put on a message', () => {
    const question = message('assistant', [asked('memory_search')]), answer = message('tool', [answered(searched)])
    for (const rows of [[question, { ...answer, withheld: true }], [question, { ...answer, runId: randomUUID() }],
        [question, { ...answer, role: 'user' }], [question]]) {
        const [shown] = history(rows)
        assert.equal(shown.lookups, undefined)
        assert.deepEqual(shown.tools, ['memory_search'])
    }
    assert.equal(history([{ ...question, withheld: true }, answer])[0].lookups, undefined)
})

test('A message with a lookup is never folded away with other tool lines', () => {
    const other = () => ({ ...asked('files_read'), toolCallId: randomUUID() })
    const [mixed, , first, second] = history([
        message('assistant', [asked('memory_search'), other(), other()]), message('tool', [answered(searched)]),
        message('assistant', [other()]), message('assistant', [other()]),
    ])
    assert.deepEqual([mixed.tools, mixed.lookups.length], [['files_read', 'files_read'], 1])
    const { rows, groups } = toolGroups([mixed, first, second])
    assert.deepEqual(rows, [mixed, first])
    assert.deepEqual([...groups], [[first.id, [first, second]]])
})
