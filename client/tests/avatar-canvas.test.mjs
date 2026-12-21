import assert from 'node:assert/strict'
import { setImmediate } from 'node:timers/promises'
import test from 'node:test'
import { avatarCanvas } from '../src/call/avatarCanvas.ts'

function surface(t) {
    const pending = []
    const painted = []
    const closed = []
    const states = []
    const original = globalThis.createImageBitmap
    globalThis.createImageBitmap = (blob) => {
        assert.equal(blob.type, 'image/jpeg')
        const { promise, resolve, reject } = Promise.withResolvers()
        pending.push({
            size: blob.size,
            finish: () => resolve({ width: blob.size, height: 8, close: () => closed.push(blob.size) }),
            reject,
        })
        return promise
    }
    t.after(() => {
        if (original) globalThis.createImageBitmap = original
        else delete globalThis.createImageBitmap
    })
    const canvas = {
        getContext: () => ({ drawImage: (image) => painted.push(image.width) }),
    }
    const show = avatarCanvas(canvas, state => states.push(state))
    return { canvas, show, pending, painted, closed, states }
}

test('the avatar decodes one picture at a time, coalesces backlog and releases bitmaps', async t => {
    const { canvas, show, pending, painted, closed, states } = surface(t)
    show(new Uint8Array(10))
    show(new Uint8Array(20))
    show(new Uint8Array(30))
    assert.equal(canvas.hidden, true)
    assert.equal(pending.length, 1)
    pending.shift().finish()
    await setImmediate()
    assert.deepEqual(pending.map(item => item.size), [30])
    pending.shift().finish()
    await setImmediate()
    assert.deepEqual(painted, [10, 30])
    assert.deepEqual(closed, painted)
    assert.deepEqual(states, ['live'])
    assert.deepEqual([canvas.width, canvas.height, canvas.hidden], [30, 8, false])
    show(null)
    assert.equal(canvas.hidden, true)
    assert.equal(canvas.width, 0)
    assert.deepEqual(states, ['live', 'loading'])
})

test('a clear drops queued pictures and prevents late decode from repainting the call', async t => {
    const { show, pending, painted, closed, states } = surface(t)
    show(new Uint8Array(10))
    show(new Uint8Array(20))
    show(null)
    pending.shift().finish()
    await setImmediate()
    assert.deepEqual(closed, [10])
    assert.deepEqual(painted, [])
    assert.deepEqual(states, [])
    assert.equal(pending.length, 0)
})

test('a failed decode reveals the portrait and the next good picture restores the avatar', async t => {
    const { canvas, show, pending, states } = surface(t)
    for (const valid of [true, false, true]) {
        show(new Uint8Array(10))
        if (valid) pending.shift().finish()
        else pending.shift().reject(new Error('Invalid data'))
        await setImmediate()
        assert.equal(canvas.hidden, !valid)
    }
    assert.deepEqual(states, ['live', 'failed', 'live'])
})
