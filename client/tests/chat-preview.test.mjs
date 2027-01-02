import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

test('opening a chat file preview keeps the composer mounted', () => {
    const source = readFileSync(new URL('../src/Chat.tsx', import.meta.url), 'utf8')
    assert.match(source, /<ChatComposer/)
    assert.doesNotMatch(
        source,
        /if \(preview\)\s*return/,
        'Replacing the chat tree unmounts ChatComposer and drops the draft, attachments, and paste readiness.',
    )
    assert.match(source, /preview && \{ display: 'none' \}/)
})
