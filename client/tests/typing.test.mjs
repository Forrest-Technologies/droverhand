import { test } from 'node:test'
import assert from 'node:assert/strict'
import { actionName, alternative, lineGesture, sendGesture } from '../src/typing.ts'
test('either preferred action has a distinct, labeled fallback', () => {
    for (const choice of ['queue', 'steer']) {
        const other = alternative(choice)
        assert.notEqual(actionName[other], actionName[choice])
        assert.equal(alternative(other), choice)
    }
})
test('plain Return, composing input and ambiguous keyboard chords never send', () => {
    const key = { key: 'Enter' }
    assert.ok(sendGesture({ ...key, metaKey: true }))
    assert.ok(sendGesture({ ...key, ctrlKey: true }))
    assert.ok(!sendGesture(key))
    for (const extra of [
        { key: 'a' },
        { isComposing: true },
        { shiftKey: true },
        { altKey: true },
        { metaKey: true },
    ]) {
        assert.ok(!sendGesture({ ...key, ctrlKey: true, ...extra }))
    }
})
test('with Enter alone sending, Ctrl or Cmd + Enter starts a new line and nothing does both', () => {
    const key = { key: 'Enter' }
    assert.ok(sendGesture(key, 'Plain') && !lineGesture(key, 'Plain'))
    for (const chord of [{ ctrlKey: true }, { metaKey: true }]) {
        assert.ok(lineGesture({ ...key, ...chord }, 'Plain'))
        assert.ok(!sendGesture({ ...key, ...chord }, 'Plain'))
        for (const other of ['Enter', 'Modified', 'Button']) assert.ok(!lineGesture({ ...key, ...chord }, other))
        for (const extra of [{ isComposing: true }, { keyCode: 229 }, { shiftKey: true }, { altKey: true }])
            assert.ok(!lineGesture({ ...key, ...chord, ...extra }, 'Plain'))
    }
})
import { decode, encode, previewOf } from '../src/parts.ts'
test('restoring server file metadata supports preview without breaking older drafts', () => {
    const old = { id: '123', name: 'plan.txt', size: 5 }
    const current = { ...old, kind: 'text', contentType: 'text/plain' }
    const parts = decode(encode({ files: [old, current] }))
    assert.equal(previewOf(parts.files[0]), undefined)
    assert.deepEqual(previewOf(parts.files[1]), current)
})

import { defaults, readingStyle } from '../src/typing.ts'
test('chat layout follows theme unless explicitly overridden and width is independent', () => {
    assert.deepEqual(readingStyle(defaults, true), { document: true, maxWidth: 724 })
    assert.deepEqual(readingStyle({ ...defaults, width: 'Full', layout: 'Bubbles' }, true), {
        document: false,
        maxWidth: undefined,
    })
    assert.deepEqual(readingStyle({ ...defaults, width: 'Wide', layout: 'Document' }, false), {
        document: true,
        maxWidth: 864,
    })
})
