import test from 'node:test'
import assert from 'node:assert/strict'
import { createAndroidFileOperations } from '../src/androidFiles.ts'
import { attachmentReadBytes } from '../src/attachmentBounds.ts'

function nativeFor(bytes, extra = {}) {
    const held = new Map()
    const reads = []
    const picks = []
    const native = {
        reads,
        picks,
        released: [],
        saved: [],
        async pick(options) {
            picks.push(options)
            if (extra.cancel) return null
            if (extra.problem) {
                return {
                    id: '',
                    name: '',
                    size: 0,
                    contentType: '',
                    kind: 'file',
                    problem: extra.problem,
                }
            }
            const localId = 'android-file-1'
            held.set(localId, bytes)
            return {
                id: localId,
                name: extra.name ?? 'notes.txt',
                size: extra.size ?? bytes.byteLength,
                contentType: extra.contentType ?? 'text/plain',
                kind: extra.kind ?? 'file',
                width: extra.width,
                height: extra.height,
            }
        },
        async read(localId, offset, length) {
            reads.push({ localId, offset, length })
            const file = held.get(localId)
            if (!file) throw new Error('The file is no longer available.')
            return Buffer.from(file.subarray(offset, offset + length)).toString('base64')
        },
        async release(localId) {
            held.delete(localId)
            native.released.push(localId)
        },
        async save(name, bytesBase64) {
            native.saved.push({ name, bytes: Buffer.from(bytesBase64, 'base64') })
        },
    }
    return native
}

test('android files turn a native pick into a scoped handle and release it', async () => {
    const bytes = new Uint8Array(attachmentReadBytes + 3)
    bytes[0] = 4
    bytes[attachmentReadBytes] = 8
    const native = nativeFor(bytes, { width: 12, height: 8, contentType: 'image/png', name: 'shot.png' })
    const files = createAndroidFileOperations(native)
    const picked = await files.pick({ purpose: 'attachment' })
    assert.equal(picked.localId, 'android-file-1')
    assert.equal(picked.name, 'shot.png')
    assert.equal(picked.width, 12)
    assert.deepEqual(native.picks, [{ mimeTypes: ['*/*'], purpose: 'attachment' }])
    const chunks = []
    for await (const chunk of picked.read(new AbortController().signal)) chunks.push(chunk)
    assert.equal(Buffer.concat(chunks).equals(Buffer.from(bytes)), true)
    assert.equal(native.reads[0].length, attachmentReadBytes)
    await picked.release()
    await picked.release()
    assert.deepEqual(native.released, ['android-file-1'])
    await files.save({ name: 'notes a.md', contentType: 'text/plain', bytes: new Uint8Array([1, 2]) })
    assert.equal(native.saved[0].name, 'notes a.md')
    assert.deepEqual(native.saved[0].bytes, Buffer.from([1, 2]))
})

test('android files open a portrait picker and keep a host problem', async () => {
    const native = nativeFor(new Uint8Array([1, 2, 3]), {
        name: 'face.png',
        contentType: 'image/png',
        kind: 'image',
        width: 8,
        height: 8,
    })
    const files = createAndroidFileOperations(native)
    const picked = await files.pick({ purpose: 'portrait' })
    assert.equal(picked.localId, 'android-file-1')
    assert.deepEqual(native.picks, [
        {
            mimeTypes: ['image/png', 'image/jpeg', 'image/webp'],
            maxBytes: 4 * 1024 * 1024,
            purpose: 'portrait',
        },
    ])
    const refused = createAndroidFileOperations(nativeFor(new Uint8Array([1]), { problem: 'Select a PNG, JPEG, WebP, or GIF image up to 4 MB.' }))
    assert.deepEqual(await refused.pick({ purpose: 'portrait' }), {
        problem: 'Select a PNG, JPEG, WebP, or GIF image up to 4 MB.',
    })
})

test('android files treat a cancelled picker as no file and fail closed without a module', async () => {
    const cancelled = createAndroidFileOperations(nativeFor(new Uint8Array([1]), { cancel: true }))
    assert.equal(await cancelled.pick({ purpose: 'attachment' }), null)
    const missing = createAndroidFileOperations(null)
    await assert.rejects(missing.pick({ purpose: 'attachment' }), /unavailable/)
})

test('Android forwards the project picker purpose to the host', async () => {
    const native = nativeFor(new Uint8Array([1]), { cancel: true })
    await createAndroidFileOperations(native).pick({ purpose: 'project' })
    assert.deepEqual(native.picks, [{ mimeTypes: ['*/*'], purpose: 'project' }])
})
