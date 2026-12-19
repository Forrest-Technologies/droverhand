import assert from 'node:assert/strict'
import { test } from 'node:test'
import { changes } from '../src/signals.ts'

test('seen and other chat activity refresh the list without moving the open chat', () => {
    assert.deepEqual(
        changes(
            [
                { kind: 'thread.seen', threadId: 'a' },
                { kind: 'run.finished', threadId: 'b' },
            ],
            'a',
        ),
        { inbox: true, history: false, reactions: [] },
    )
})
test('only reactions on the selected conversation are read and duplicates coalesce', () => {
    const signal = { kind: 'message.changed', threadId: 'a', messageId: '1' }
    assert.deepEqual(changes([signal, signal, { ...signal, threadId: 'b', messageId: '2' }], 'a'), {
        inbox: false,
        history: false,
        reactions: ['1'],
    })
})
test('a reconnect or a thread change supersedes partial refreshes', () => {
    for (const kind of ['reconnected', 'thread.changed', 'run.finished', 'approval.waiting']) {
        const updates = [
            { kind: 'message.changed', threadId: 'a', messageId: '1' },
            { kind, threadId: 'a' },
        ]
        assert.deepEqual(changes(updates, 'a'), { inbox: true, history: true, reactions: [] })
        assert.deepEqual(changes(updates), { inbox: true, history: false, reactions: [] })
    }
})
