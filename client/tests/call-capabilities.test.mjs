import assert from 'node:assert/strict'
import test from 'node:test'
import { videoAvailableFromBody } from '../src/call/capabilities.ts'
import { callCapabilitiesPath } from '../src/call/frames.ts'

test('only a literal true in a JSON object grants video', () => {
    assert.equal(videoAvailableFromBody({ videoAvailable: true }), true)
    assert.equal(videoAvailableFromBody({ videoAvailable: true, extra: 1 }), true)
    assert.equal(videoAvailableFromBody({ videoAvailable: false }), false)
    assert.equal(videoAvailableFromBody({ videoAvailable: 'true' }), false)
    assert.equal(videoAvailableFromBody({ videoAvailable: 1 }), false)
    assert.equal(videoAvailableFromBody({}), false)
    assert.equal(videoAvailableFromBody(null), false)
    assert.equal(videoAvailableFromBody([{ videoAvailable: true }]), false)
})

test('the capabilities path stays on the signed-in call route', () => {
    assert.equal(
        callCapabilitiesPath('space-a', 'thread-1'),
        '/api/spaces/space-a/threads/thread-1/call/capabilities',
    )
})
