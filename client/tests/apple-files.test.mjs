import test from 'node:test'
import assert from 'node:assert/strict'
import { createAppleFileOperations } from '../src/appleFiles.ts'
import { resolveAttachmentHandle } from '../src/attachmentHost.ts'
import { attachmentReadBytes } from '../src/attachmentBounds.ts'

function nativeFor(bytes, extra = {}) {
    const held = new Map()
    const reads = []
    const native = {
        reads,
        released: [],
        saved: [],
        async pick() {
            if (extra.cancel) return null
            const localId = 'apple-1'
            held.set(localId, bytes)
            return {
                localId,
                name: extra.name ?? 'notes.txt',
                size: extra.size ?? bytes.byteLength,
                contentType: extra.contentType ?? 'text/plain',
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

test('apple files turn a native pick into a scoped handle and release it', async () => {
    const bytes = new Uint8Array(attachmentReadBytes + 3)
    bytes[0] = 4
    bytes[attachmentReadBytes] = 8
    const native = nativeFor(bytes, { width: 12, height: 8, contentType: 'image/png', name: 'shot.png' })
    const files = createAppleFileOperations(native)
    const picked = await files.pick({ purpose: 'attachment' })
    assert.equal(picked.localId, 'apple-1')
    assert.equal(picked.name, 'shot.png')
    assert.equal(picked.width, 12)
    const chunks = []
    for await (const chunk of picked.read(new AbortController().signal)) chunks.push(chunk)
    assert.equal(Buffer.concat(chunks).equals(Buffer.from(bytes)), true)
    assert.equal(native.reads[0].length, attachmentReadBytes)
    await picked.release()
    await picked.release()
    assert.deepEqual(native.released, ['apple-1'])
    await files.save({ name: 'notes a.md', contentType: 'text/plain', bytes: new Uint8Array([1, 2]) })
    assert.equal(native.saved[0].name, 'notes a.md')
    assert.deepEqual(native.saved[0].bytes, Buffer.from([1, 2]))
})

test('apple files treat a cancelled picker as no file and fail closed without a module', async () => {
    const cancelled = createAppleFileOperations(nativeFor(new Uint8Array([1]), { cancel: true }))
    assert.equal(await cancelled.pick({ purpose: 'attachment' }), null)
    const missing = createAppleFileOperations(null)
    await assert.rejects(missing.pick({ purpose: 'attachment' }), /unavailable/)
})

test('a composer paste consumes its ticket once and releases the image without opening the picker', async () => {
    const bytes = new Uint8Array([1, 2, 3])
    const native = nativeFor(bytes, { name: 'Pasted image.png', contentType: 'image/png', width: 3, height: 1 })
    const stage = native.pick
    native.pick = () => assert.fail('Unexpected picker')
    let available = true
    native.takePaste = async ticket => {
        assert.equal(ticket, 42)
        if (!available) throw new Error('Paste the image again.')
        available = false
        return stage()
    }
    const files = createAppleFileOperations(native)
    const request = { purpose: 'attachment', ticket: 42 }
    await assert.rejects(files.pick({ ...request, purpose: 'portrait' }), /Paste/)
    const image = await files.pick(request)
    assert.equal(image.contentType, 'image/png')
    assert.equal(image.width, 3)
    const chunks = []
    for await (const chunk of image.read(new AbortController().signal)) chunks.push(chunk)
    assert.deepEqual(chunks, [bytes])
    await image.release()
    assert.deepEqual(native.released, ['apple-1'])
    await assert.rejects(files.pick(request), /Paste/)
    native.takePaste = async () => null
    assert.equal(await files.pick(request), null)
    delete native.takePaste
    await assert.rejects(files.pick(request), /Paste/)
})

test('an accepted image paste previews locally before reading and keeps thumbnail bytes out of the handle', async () => {
    const native = nativeFor(new Uint8Array([1, 2, 3]))
    const thumbnail = 'data:image/png;base64,' + Buffer.from([4, 5, 6]).toString('base64')
    native.takePaste = async () => ({ ...await native.pick(), thumbnail })
    const files = createAppleFileOperations(native)
    const previews = []
    const args = { ticket: 4, onThumbnail: uri => previews.push(uri) }
    const picked = await resolveAttachmentHandle(files, args)
    assert.deepEqual(previews, [thumbnail])
    assert.deepEqual(native.reads, [])
    assert.equal('thumbnail' in picked, false)
    await picked.release()
    native.takePaste = async () => null
    assert.equal(await resolveAttachmentHandle(files, args), null)
    const ordinary = await resolveAttachmentHandle(files, { onThumbnail: args.onThumbnail })
    await ordinary.release()
    assert.deepEqual(previews, [thumbnail])
})

test('a failed thumbnail consumer releases the staged picture exactly once', async () => {
    const native = nativeFor(new Uint8Array([1]))
    native.takePaste = async () => ({ ...await native.pick(), thumbnail: 'sample preview' })
    const files = createAppleFileOperations(native)
    await assert.rejects(resolveAttachmentHandle(files, {
        ticket: 1,
        onThumbnail() { throw new Error('Draft closed') },
    }), /Draft closed/)
    assert.deepEqual(native.released, ['apple-1'])
})
