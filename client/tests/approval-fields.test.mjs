import test from 'node:test'
import assert from 'node:assert/strict'
import { approvalFields } from '../src/approvalFields.ts'

test('plan changes lead with the action and decoded prose, and hide year-one due dates', () => {
    const rows = approvalFields(String.raw`{"due":"0001-01-01T00:00:00Z","entry_id":"sample","list":"loops","operation":"change","text":"Teacher\u2019s notes\n23\u201349"}`, 'plan.update')
    assert.deepEqual(rows, [
        { label: '', value: 'Update an entry in Open loops' },
        { label: 'Proposed text', value: 'Teacher’s notes\n23–49' },
    ])
})

test('only year-one due dates are hidden, including in drafts without a tool name', () => {
    const plan = due => approvalFields(JSON.stringify({ operation: 'add', list: 'ideas', due }), 'plan.update')
    assert.equal(plan('0001-12-31T12:00:00+00:00').length, 1)
    assert.deepEqual(approvalFields('{"due":"0001-01-01","text":"Sample"}'), [{ label: 'Text', value: 'Sample' }])
    assert.deepEqual(plan('2026-12-25T12:00:00Z')[1], { label: 'Due date', value: '2026-12-25T12:00:00Z' })
    assert.deepEqual(plan('')[1], { label: 'Due date', value: 'Clear the due date' })
})

test('removal identifies the entry and unexpected fields remain visible', () => {
    const rows = approvalFields('{"operation":"remove","list":"ideas","entry_id":"sample","extra":false}', 'plan.update')
    assert.deepEqual(rows.map(row => row.value), ['Remove an entry from Ideas', 'sample', 'false'])
})

test('drafts and other tools preserve nested values, empty arguments and plain previews', () => {
    assert.deepEqual(approvalFields('{"send_to":[{"name":"Sample"}],"count":0}'), [
        { label: 'Send to / Item 1 / Name', value: 'Sample' },
        { label: 'Count', value: '0' },
    ])
    assert.deepEqual(approvalFields('{}'), [])
    assert.equal(approvalFields('Sample draft'), null)
    assert.equal(approvalFields('{"body":"Partial'), null)
})
