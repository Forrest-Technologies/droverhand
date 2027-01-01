import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { createAndroidSharing } from '../src/androidSharing.ts'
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
        resetShares() { incoming = null },
        async writeShare(name, chunk) { chunks.push({ name, bytes: Buffer.from(chunk, 'base64') }) },
        async showShare(type) { sheets.push(type) },
        cancelShare() { cancelled++ },
    }
    const host = createAndroidSharing(native, {
        read: async () => Buffer.from('abc').toString('base64'),
        release: async id => { released.push(id) },
    }, { addListener(event, fn) {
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
    return { text: 'Sample note', files: ids.map(id => ({ ...file, id })) }
}

test('a cold share while signed out drops the payload without staging or carrying it into sign-in', async () => {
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

test('review is local, cancellation releases every file, and applying to one draft cannot replay', async () => {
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

test('a batch above the remaining draft allowance rolls back only its own uploads', async () => {
    const app = setup()
    app.watch()
    app.offer(sample('one', 'two'))
    await pause()
    await assert.rejects(app.review.add(thread, 1, () => {}, assert.fail), /limit/)
    assert.deepEqual(app.calls.map(([method]) => method), ['GET', 'POST', 'GET', 'DELETE'])
    assert.ok(app.calls.at(-1)[1].endsWith('/files/' + file.id))
    assert.deepEqual(app.released, ['one', 'two'])
})

test('late shares, text and bytes cannot cross a generation, server, person or space', async () => {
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

test('only an explicit share downloads and opens the sheet, reset and abort prevent handoff', async () => {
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

test('outgoing writes are chunked, and cancelling between chunks removes the partial copy', async () => {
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

test('Android declares single and multiple shares and grants read access to a unique outgoing file', async () => {
    const root = new URL('../android/app/src/main/', import.meta.url)
    const manifest = await readFile(new URL('AndroidManifest.xml', root), 'utf8')
    assert.match(manifest, /android.intent.action.SEND"/)
    assert.match(manifest, /android.intent.action.SEND_MULTIPLE"/)
    const source = await readFile(new URL('java/com/forresttechnologies/drover/react/AndroidShares.kt', root), 'utf8')
    assert.match(source, /Intent.createChooser/)
    assert.match(source, /FLAG_GRANT_READ_URI_PERMISSION/)
    assert.doesNotMatch(source, /FLAG_GRANT_WRITE_URI_PERMISSION|FLAG_GRANT_PERSISTABLE_URI_PERMISSION/)
    assert.match(source, /FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY/)
})

test('cancel during provider staging ignores and releases a late result', async t => {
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

test('the share cap narrows a larger server limit before buffering the download', async () => {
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

test('a later share survives both a late provider failure and a late successful read', async () => {
    for (const failed of [false, true]) {
        const app = setup()
        const slow = Promise.withResolvers()
        app.offer(slow.promise)
        app.watch()
        app.offer({ text: 'New note', files: [] })
        await pause()
        const latest = app.review
        if (failed) slow.reject(new Error('provider closed'))
        else slow.resolve(sample('stale'))
        await pause()
        assert.equal(app.review, latest)
        assert.equal(latest.text, 'New note')
        assert.ok(latest.current())
        assert.deepEqual(app.released, failed ? [] : ['stale'])
        assert.deepEqual(app.calls, [])
    }
})

test('a failed provider read can be retried and a consumed share is absent after restart', async () => {
    const app = setup()
    const stop = app.watch()
    app.offer(Promise.reject(new Error('provider closed')))
    await pause()
    assert.match(app.review.problem, /read this share/)
    app.offer(sample('retry'))
    await pause()
    const review = app.review
    stop()
    app.watch()
    await pause()
    assert.equal(app.review, undefined)
    assert.equal(review.current(), false)
    await review.add(thread, 0, assert.fail, assert.fail)
    assert.deepEqual(app.released, ['retry'])
    assert.deepEqual(app.calls, [])
})

test('a closed draft rolls back its staged upload when the composer refuses the commit', async () => {
    const app = setup()
    app.watch()
    app.offer(sample('closed'))
    await pause()
    await assert.rejects(app.review.add(thread, 0, () => {}, () => {
        throw new Error('The chat was closed.')
    }), /closed/)
    assert.deepEqual(app.calls.map(([method]) => method), ['GET', 'POST', 'DELETE'])
    assert.ok(app.calls.at(-1)[1].endsWith('/files/' + file.id))
    assert.deepEqual(app.released, ['closed'])
})

test('an account change during the second upload never deletes through the replacement account', async () => {
    const app = setup()
    const fetch = app.gateway.fetch
    const started = Promise.withResolvers()
    const resume = Promise.withResolvers()
    let uploads = 0
    app.gateway.fetch = async (url, init) => {
        const response = await fetch(url, init)
        if (init.method === 'POST' && ++uploads === 2) {
            started.resolve()
            await resume.promise
        }
        return response
    }
    app.watch()
    app.offer(sample('first', 'second'))
    await pause()
    const commits = []
    const adding = app.review.add(thread, 0, () => {}, files => commits.push(files))
    await started.promise
    app.reset({ userId: randomUUID() })
    app.watch()
    resume.resolve()
    await assert.rejects(adding)
    assert.deepEqual(commits, [])
    assert.equal(app.review, undefined)
    assert.deepEqual(app.calls.map(([method]) => method), ['GET', 'POST', 'GET', 'POST'])
    assert.deepEqual(app.released, ['first', 'second'])
})
