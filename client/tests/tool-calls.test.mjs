import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { readable, shownCalls } from '../src/toolCalls.ts'
import { projectHistory } from '../src/view.ts'

const thread = { id: randomUUID(), botId: randomUUID(), isMain: true }
const person = randomUUID()
const runId = randomUUID()
const at = '2026-12-26T10:00:00+00:00'

const message = (role, parts, more) => ({
    id: randomUUID(), threadId: thread.id, runId, role, position: 1, runPrincipalUserId: person, createdAt: at, parts, ...more,
})
const asked = (toolCallId, toolName, given) =>
    ({ kind: 'tool_call', toolCallId, toolName, arguments: given === undefined ? null : JSON.stringify(given) })
const answered = (toolCallId, value, isError = false) =>
    ({ kind: 'tool_result', toolCallId, result: JSON.stringify(value), isError })
const history = messages => projectHistory(thread, { messages }, person).messages

test('each tool line keeps the arguments it sent and the result its run recorded', () => {
    const [read, run, open] = [randomUUID(), randomUUID(), randomUUID()]
    const [reply] = history([
        message('assistant', [
            asked(read, 'files.read', { path: 'notes.md' }),
            asked(run, 'shell.run', { command: 'ls' }),
            asked(open, 'browser.open'),
        ]),
        message('tool', [answered(read, { text: 'Hello' }), answered(run, { error: 'No such file' }, true)]),
    ])
    assert.deepEqual(reply.tools, ['files.read', 'shell.run', 'browser.open'])
    assert.deepEqual(shownCalls(reply), [
        { id: read, name: 'files.read', label: 'files.read', arguments: '{"path":"notes.md"}', result: '{"text":"Hello"}', failed: false },
        { id: run, name: 'shell.run', label: 'shell.run', arguments: '{"command":"ls"}', result: '{"error":"No such file"}', failed: true },
        { id: open, name: 'browser.open', label: 'browser.open' },
    ])
})

test('a call another piece already draws keeps no details, and the rest still line up', () => {
    const [search, write] = [randomUUID(), randomUUID()]
    const [reply] = history([
        message('assistant', [asked(search, 'memory_search', { query: 'plan' }), asked(write, 'files.write', { path: 'a' })]),
        message('tool', [answered(search, { query: 'plan', results: [] }), answered(write, { ok: true })]),
    ])
    assert.equal(reply.lookups.length, 1)
    assert.deepEqual(reply.tools, ['files.write'])
    assert.deepEqual(shownCalls(reply).map(call => call.id), [write])
})

test('a result from another run is not shown as this call’s result', () => {
    const call = randomUUID()
    const [reply] = history([
        message('assistant', [asked(call, 'files.read', { path: 'a' })]),
        message('tool', [answered(call, { text: 'other' })], { runId: randomUUID() }),
    ])
    assert.equal(shownCalls(reply)[0].result, undefined)
})

test('calls that no longer match their lines show the plain names', () => {
    const call = randomUUID()
    const [reply] = history([message('assistant', [asked(call, 'files.read', {})])])
    assert.ok(shownCalls(reply))
    assert.equal(shownCalls({ ...reply, tools: ['files.read', 'files.read'] }), undefined)
    assert.equal(shownCalls({ ...reply, tools: ['shell.run'] }), undefined)
    assert.equal(shownCalls({ ...reply, toolCalls: undefined }), undefined)
})

test('a withheld tool row gives no result, and a repeated call id keeps each line', () => {
    const call = randomUUID()
    const [reply] = history([
        message('assistant', [asked(call, 'files.read', {}), asked(call, 'files.read', {})]),
        message('tool', [answered(call, { text: 'hidden' })], { withheld: true }),
    ])
    assert.deepEqual(shownCalls(reply).map(item => [item.id, item.result]), [[call, undefined], [call, undefined]])
})

test('a call drawn as a chat note keeps no details, and the rest still line up', () => {
    const [note, read] = [randomUUID(), randomUUID()]
    const [reply] = projectHistory({ ...thread, isYours: true }, { messages: [
        message('assistant', [asked(note, 'memory_save', { text: 'Likes tea' }), asked(read, 'files.read', {})]),
        message('tool', [answered(note, { aboutYou: { action: 'save', text: 'Likes tea' } }), answered(read, { ok: true })]),
    ] }, person).messages
    assert.equal(reply.chatNotes.length, 1)
    assert.deepEqual(reply.tools, ['files.read'])
    assert.deepEqual(shownCalls(reply).map(item => [item.id, item.result]), [[read, '{"ok":true}']])
})

test('details read as laid-out JSON, and text that holds one string shows the string', () => {
    assert.deepEqual(readable('{"a":[1,{"b":null}]}'), { text: '{\n  "a": [\n    1,\n    {\n      "b": null\n    }\n  ]\n}', language: 'json' })
    assert.deepEqual(readable('"line one\\nline two"'), { text: 'line one\nline two', language: 'text' })
    assert.deepEqual(readable('not json'), { text: 'not json', language: 'text' })
    assert.deepEqual(readable('42'), { text: '42', language: 'json' })
    assert.deepEqual(readable('{"id":12345678901234567890}'), { text: '{\n  "id": 12345678901234567890\n}', language: 'json' })
})
