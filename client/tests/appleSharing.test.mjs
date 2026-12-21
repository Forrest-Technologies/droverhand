import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { createAppleSharing } from '../src/appleSharing.ts'
import { createFileSharing } from '../src/fileSharing.ts'
import { createAttachmentHandlers } from '../src/attachmentHandlers.ts'
import { attachmentReadBytes } from '../src/attachmentBounds.ts'

const file = { id: randomUUID(), name: 'Sample.txt', size: 3, kind: 'text', contentType: 'text/plain' }
const thread = randomUUID()
const pause = () => new Promise(resolve => setImmediate(resolve))

function setup() {
    let scope = { origin: 'https://sample.test', spaceId: randomUUID(), userId: randomUUID(),
        email: 'sample@example.test', generation: 1 }
    const resets = new Set()
    const calls = [], released = [], chunks = [], sheets = [], reads = []
    let wake, review, incoming, cancelled = 0
    const native = {
        async takeShare(accept) {
            reads.push(accept)
            const next = incoming
            incoming = null
            if (!accept && next) return {}
            return next
        },
        cancelShareRead() {},
        resetShares() { incoming = null },
        async read() { return Buffer.from('abc').toString('base64') },
        async release(id) { released.push(id) },
        async writeShare(name, chunk) { chunks.push({ name, bytes: Buffer.from(chunk, 'base64') }) },
        async showShare(type) { sheets.push(type) },
        cancelShare() { cancelled++ },
    }
    const host = createAppleSharing(native, native, { addListener(event, fn) {
        assert.equal(event, 'droverShare')
        wake = fn
        return { remove: () => { wake = undefined } }
    } })
    const rules = { maxFileBytes: 1024, maxFilesPerMessage: 2, hasSandbox: true, modelReadsImages: false }
    const gateway = {
        scope: () => scope,
        onReset(fn) { resets.add(fn); return () => resets.delete(fn) },
        authorize: async () => ({ credentials: 'omit', bearer: randomUUID() }),
        async fetch(url, init) {
            calls.push([init.method, new URL(url).pathname])
            let data = rules, status = 200
            if (init.method === 'POST') {
                assert.equal(Buffer.from(await init.body.next(init.signal)).toString(), 'abc')
                assert.equal(await init.body.next(init.signal), null)
                data = file
                status = 201
            } else if (init.method === 'DELETE') status = 204
            return { ok: true, type: 'basic', status, text: async () => JSON.stringify(data),
                headers: new Headers({ 'Content-Type': 'text/plain' }), bytes: async () => Buffer.from('abc') }
        },
    }
    const controls = createFileSharing(host, gateway, createAttachmentHandlers(gateway))
    return {
        calls, released, chunks, sheets, reads, native, host, controls, gateway,
        get cancelled() { return cancelled },
        get review() { return review },
        watch(accept = true) { return controls.watch(accept, value => { review = value }) },
        offer(payload) { incoming = payload; wake?.() },
        reset(changes) {
            scope = { ...scope, ...changes }
            for (const fn of resets) fn()
        },
    }
}

function sample(...ids) {
    return { text: 'Sample note', files: ids.map(id => ({ ...file, localId: id })) }
}

test('a cold Apple share while signed out drops the payload without staging or carrying it into sign-in', async () => {
    const app = setup()
    app.offer(sample('one'))
    const stop = app.watch(false)
    await pause()
    assert.match(app.review.problem, /Sign in/)
    assert.deepEqual(app.reads, [false])
    stop()
    app.watch()
    await pause()
    assert.equal(app.review, undefined)
    assert.deepEqual(app.calls, [])
})

test('Apple review is local, cancellation releases every file, and applying to one draft cannot replay', async () => {
    const app = setup()
    app.watch()
    app.offer(sample('first', 'second'))
    await pause()
    assert.deepEqual(app.review.files, Array(2).fill({ name: file.name, size: file.size }))
    assert.deepEqual(app.calls, [])
    app.review.discard()
    assert.deepEqual(app.released, ['first', 'second'])
    app.offer(sample('third'))
    await pause()
    const added = []
    const add = () => app.review.add(thread, 1, () => {}, files => added.push(files))
    await Promise.all([add(), add()])
    assert.deepEqual(added, [[file]])
    assert.deepEqual(app.calls.map(([method, path]) => [method, path.slice(path.indexOf('/threads'))]), [
        ['GET', '/threads/' + thread + '/attachment-rules'], ['POST', '/threads/' + thread + '/files'],
    ])
    assert.deepEqual(app.released, ['first', 'second', 'third'])
})

test('an Apple batch above the remaining draft allowance rolls back only its own uploads', async () => {
    const app = setup()
    app.watch()
    app.offer(sample('one', 'two'))
    await pause()
    await assert.rejects(app.review.add(thread, 1, () => {}, assert.fail), /limit/)
    assert.deepEqual(app.calls.map(([method]) => method), ['GET', 'POST', 'GET', 'DELETE'])
    assert.ok(app.calls.at(-1)[1].endsWith('/files/' + file.id))
    assert.deepEqual(app.released, ['one', 'two'])
})

test('late Apple shares, text and bytes cannot cross a generation, server, person or space', async () => {
    for (const change of [{ generation: 2 }, { origin: 'https://another.test' }, { userId: randomUUID() }, { spaceId: randomUUID() }]) {
        const app = setup()
        app.watch()
        app.offer(sample('held'))
        await pause()
        const old = app.review
        const late = Promise.withResolvers()
        app.offer(late.promise)
        app.reset(change)
        late.resolve(sample('late'))
        await pause()
        assert.equal(app.review, undefined)
        await old.add(thread, 0, assert.fail, assert.fail)
        assert.deepEqual(app.calls, [])
        assert.deepEqual(app.released, ['held', 'late'])
    }
})

test('only an explicit Apple share downloads and opens the sheet, reset and abort prevent handoff', async () => {
    const app = setup()
    app.watch()
    await pause()
    assert.deepEqual(app.calls, [])
    await app.controls.share(file, new AbortController())
    assert.deepEqual(app.sheets, ['text/plain'])
    assert.equal(app.chunks[0].name, file.name)
    assert.equal(app.chunks[0].bytes.toString(), 'abc')
    const controller = new AbortController()
    const cancelled = app.controls.share(file, controller)
    controller.abort()
    await assert.rejects(cancelled)
    const waiting = app.controls.share(file, new AbortController())
    app.reset({ generation: 2 })
    await assert.rejects(waiting)
    assert.equal(app.sheets.length, 1)
})

test('Apple outgoing writes are chunked, and cancelling between chunks removes the partial copy', async () => {
    const app = setup()
    const bytes = new Uint8Array(attachmentReadBytes + 1)
    await app.host.send({ ...file, bytes }, new AbortController().signal)
    assert.deepEqual(app.chunks.map(c => [c.name, c.bytes.length]), [[file.name, attachmentReadBytes], [null, 1]])
    const controller = new AbortController()
    app.native.writeShare = async () => controller.abort()
    await assert.rejects(app.host.send({ ...file, bytes }, controller.signal))
    assert.ok(app.cancelled)
    assert.equal(app.sheets.length, 1)
})

test('the Apple share host uses the system sheet and keeps default packaging free of the extension', async () => {
    const root = new URL('../apple/', import.meta.url)
    const host = await readFile(new URL('Sharing/DroverSharing.mm', root), 'utf8')
    assert.match(host, /UIActivityViewController/)
    assert.match(host, /popoverPresentationController/)
    assert.doesNotMatch(host, /openURL/)
    const extension = await readFile(new URL('ShareExtension/ShareViewController.mm', root), 'utf8')
    assert.match(extension, /completeRequestReturningItems/)
    assert.match(extension, /never fetches/)
    assert.doesNotMatch(extension, /NSURLSession|openURL/)
    const entry = await readFile(new URL('../index.apple.js', import.meta.url), 'utf8')
    assert.match(entry, /createAppleSharing/)
    assert.match(entry, /NativeModules.DroverSharing/)
    const build = await readFile(new URL('tools/build.sh', root), 'utf8')
    assert.doesNotMatch(build, /ShareExtension|Share\.appex|application-groups/)
})

test('cancel during Apple provider staging ignores and releases a late result', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const app = setup()
    const late = Promise.withResolvers()
    let cancelled = false
    app.native.cancelShareRead = () => { cancelled = true }
    app.offer(late.promise)
    app.watch()
    t.mock.timers.tick(500)
    assert.equal(app.review.reading, true)
    app.review.discard()
    assert.equal(cancelled, true)
    late.resolve(sample('late'))
    await pause()
    assert.deepEqual(app.released, ['late'])
    assert.deepEqual(app.calls, [])
})

test('the Apple share cap narrows a larger server limit before buffering the download', async () => {
    const app = setup()
    app.watch()
    let read = false
    app.gateway.fetch = async () => ({
        ok: true, type: 'basic', status: 200,
        text: async () => JSON.stringify({ maxFileBytes: 64 * 1024 * 1024 }),
        headers: new Headers({ 'Content-Length': String(32 * 1024 * 1024 + 1) }),
        bytes: async () => { read = true; return new Uint8Array() },
    })
    await assert.rejects(app.controls.share(file, new AbortController()), /larger/)
    assert.equal(read, false)
    assert.deepEqual(app.sheets, [])
})
