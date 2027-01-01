import test from 'node:test'
import assert from 'node:assert/strict'
import { attachmentReadBytes, attachmentRules, chatPreview, isolatedPreview, localAttachmentRefusal, pictureRefusal, pictureRefusalNeedsAdmin, storedAttachment } from '../src/attachmentBounds.ts'
import { createAttachmentHandlers } from '../src/attachmentHandlers.ts'

const origin = 'http://127.0.0.1:8080'
const space = '11111111-1111-4111-8111-111111111111'
const thread = '22222222-2222-4222-8222-222222222222'
const fileId = '33333333-3333-4333-8333-333333333333'
const grant = 'ab'.repeat(32)

function scopeOf(generation = 1, spaceId = space, nextOrigin = origin) {
    return { origin: nextOrigin, userId: 'user-1', email: 'ada@example.com', spaceId, generation }
}

function rules(extra = {}) {
    return { maxFileBytes: 1024, maxFilesPerMessage: 2, modelReadsImages: false, hasSandbox: false, ...extra }
}

function screen(extra = {}) {
    return { account: 'ada@example.com', space, ...extra }
}

function response({ status, body, type = 'application/json', headers = {}, bytes }) {
    const text = body === undefined ? '' : typeof body === 'string' ? body : JSON.stringify(body)
    return {
        ok: status >= 200 && status < 300,
        status,
        type: 'basic',
        headers: {
            get(name) {
                const key = name.toLowerCase()
                if (Object.prototype.hasOwnProperty.call(headers, key)) return headers[key]
                if (key === 'content-type') return type
                return null
            },
        },
        async text() {
            return text
        },
        async bytes(limit) {
            if (!bytes) throw new Error('This response has no bytes.')
            if (bytes.byteLength > limit) throw new Error('The body is larger than the limit.')
            return bytes
        },
    }
}

async function readBody(body, signal) {
    if (typeof body === 'string' || body == null) return body ?? null
    const chunks = []
    while (true) {
        const next = await body.next(signal)
        if (!next) break
        chunks.push(next)
    }
    return Buffer.concat(chunks)
}

function pickedFile({ bytes = new Uint8Array(), size = bytes.byteLength, name = 'notes.txt', contentType = 'text/plain', width, height, localId = 'local-1' } = {}) {
    let released = 0
    return {
        released: () => released,
        handle: {
            localId,
            name,
            size,
            contentType,
            width,
            height,
            async *read() {
                if (bytes.byteLength) yield bytes
            },
            async release() {
                released += 1
            },
        },
    }
}

function clientFor(fetch, { live = scopeOf(), authorize, timeoutMs = 5_000 } = {}) {
    let current = live
    const resets = new Set()
    const handlers = createAttachmentHandlers({
        timeoutMs,
        scope: () => current,
        onReset(listener) {
            resets.add(listener)
            return () => resets.delete(listener)
        },
        authorize:
            authorize ??
            (async () => ({ bearer: 'token-1', cookie: null, antiforgery: null, credentials: 'omit' })),
        fetch,
    })
    return {
        handlers,
        get scope() {
            return current
        },
        setScope(next) {
            current = next
        },
        reset() {
            for (const listener of resets) listener()
        },
    }
}

test('bounds, wire mapping, and preview origin are decided without a request', () => {
    const limited = rules()
    assert.deepEqual(localAttachmentRefusal({ name: 'big.bin', size: 2048, count: 0, contentType: 'text/plain', rules: limited }), {
        problem: 'This file is 2 KB. This server takes files up to 1 KB.',
        refusal: 'too_large',
    })
    assert.deepEqual(localAttachmentRefusal({ name: 'notes.txt', size: 12, count: 2, contentType: 'text/plain', rules: limited }), {
        problem: "This server's file limit per message is 2.",
        refusal: 'too_many',
    })
    assert.equal(
        localAttachmentRefusal({ name: 'photo.png', size: 12, count: 0, contentType: 'image/png', rules: limited })?.refusal,
        'model_cannot_read_images',
    )
    const photo = { name: 'photo.png', size: 12, count: 0, contentType: 'image/png' }
    const missing = localAttachmentRefusal({ ...photo, rules: rules({ hasSandbox: true }) })
    assert.equal(missing?.refusal, 'model_cannot_read_images')
    assert.equal(missing.problem, pictureRefusal)
    assert.match(pictureRefusal, /can't read pictures/)
    assert.match(pictureRefusal, /chat image reader/)
    assert.match(pictureRefusalNeedsAdmin, /space administrator/)
    assert.match(pictureRefusalNeedsAdmin, /chat image reader/)
    assert.equal(localAttachmentRefusal({ ...photo, rules: rules({ modelReadsImages: true }) }), null)
    assert.equal(
        localAttachmentRefusal({ name: 'bundle.zip', size: 12, count: 0, contentType: 'application/zip', rules: limited })?.refusal,
        'nothing_can_open_it',
    )
    assert.equal(localAttachmentRefusal({ name: 'page.pdf', size: 12, count: 0, contentType: 'application/pdf', rules: limited }), null)
    assert.equal(
        localAttachmentRefusal({ name: 'note.txt', size: 12, count: 0, contentType: 'text/plain; charset=utf-8', rules: limited }),
        null,
    )
    assert.equal(localAttachmentRefusal({ name: 'mystery', size: 12, count: 0, rules: limited }), null)
    assert.equal(
        localAttachmentRefusal({
            name: 'wide.png',
            size: 12,
            count: 0,
            contentType: 'image/png',
            width: 32_000_001,
            height: 1,
            rules: rules({ modelReadsImages: true }),
        })?.problem,
        'This picture has more than 32 million pixels.',
    )
    assert.deepEqual(attachmentRules({ maxFileBytes: '1024', maxFilesPerMessage: 2, modelReadsImages: false, hasSandbox: true }).maxFileBytes, 1024)
    assert.deepEqual(storedAttachment({ id: fileId, name: 'a.txt', contentType: 'text/plain', kind: 'text', size: '12' }), {
        id: fileId,
        name: 'a.txt',
        contentType: 'text/plain',
        kind: 'text',
        size: 12,
    })
    const png = 'iVBORw0KGgo='
    assert.equal(chatPreview({ image: png }), `data:image/png;base64,${png}`)
    assert.deepEqual(chatPreview({ markdown: '# Hi' }), { text: '# Hi', cut: false })
    assert.equal(chatPreview({ refusal: 1, markdown: 'hidden' }), null)
    assert.equal(chatPreview({ image: 'AAAA' }), null)
    assert.equal(chatPreview({ pages: [{ number: 1, text: 'One' }] }).text, 'One')
    assert.equal(chatPreview({ diagram: { direction: 'LR', nodes: [], edges: [] } }), null)
    const safe = `https://preview.example.org/preview/file?grant=${grant}`
    assert.equal(isolatedPreview('https://chat.example.com', safe, grant), safe)
    assert.equal(isolatedPreview('https://chat.example.com', `https://files.example.com/preview/file?grant=${grant}`, grant), null)
    assert.equal(isolatedPreview('https://chat.example.com', `http://preview.example.org/preview/file?grant=${grant}`, grant), null)
    assert.equal(isolatedPreview('https://chat.example.com', `https://preview.example.org/preview/file?grant=${'cd'.repeat(32)}`, grant), null)
    assert.throws(() => chatPreview({ image: '!!!!' }), /could not be read/)
})

test('upload streams a known file to the thread and reports progress', async () => {
    const bytes = new Uint8Array(attachmentReadBytes + 1)
    bytes[0] = 7
    bytes[attachmentReadBytes] = 9
    const events = []
    const calls = []
    const picked = pickedFile({ bytes, name: 'a b.md', contentType: 'text/markdown' })
    const { handlers } = clientFor(async (url, init) => {
        const body = await readBody(init.body, init.signal)
        calls.push({
            url,
            method: init.method,
            type: init.headers.get('content-type'),
            authorization: init.headers.get('authorization'),
            antiforgery: init.headers.get('x-xsrf-token'),
            redirect: init.redirect,
            credentials: init.credentials,
            body,
        })
        if (url.endsWith('/attachment-rules')) return response({ status: 200, body: rules({ maxFileBytes: bytes.byteLength }) })
        return response({
            status: 201,
            body: { id: fileId, name: 'a b.md', contentType: 'text/markdown', kind: 'text', size: String(bytes.byteLength) },
        })
    })
    const result = await handlers.handle(
        'attach',
        { ...screen(), thread, count: 1, handle: picked.handle },
        (event) => events.push(event),
    )
    assert.deepEqual(result, {
        id: fileId,
        name: 'a b.md',
        contentType: 'text/markdown',
        kind: 'text',
        size: bytes.byteLength,
    })
    assert.deepEqual(events, [
        { kind: 'upload', sent: attachmentReadBytes, total: bytes.byteLength },
        { kind: 'upload', sent: bytes.byteLength, total: bytes.byteLength },
    ])
    const posted = calls.find((call) => call.method === 'POST')
    assert.equal(posted.url, `${origin}/api/spaces/${space}/threads/${thread}/files?name=a%20b.md`)
    assert.equal(posted.type, 'application/octet-stream')
    assert.equal(posted.authorization, 'Bearer token-1')
    assert.equal(posted.antiforgery, null)
    assert.equal(posted.redirect, 'manual')
    assert.equal(posted.credentials, 'omit')
    assert.deepEqual(posted.body, Buffer.from(bytes))
    assert.equal(picked.released(), 1)
    handlers.dispose()
})

test('a browser upload sends the antiforgery token and not a bearer', async () => {
    const bytes = new Uint8Array([1, 2, 3])
    const calls = []
    const picked = pickedFile({ bytes })
    const { handlers } = clientFor(
        async (url, init) => {
            calls.push({
                method: init.method,
                authorization: init.headers.get('authorization'),
                antiforgery: init.headers.get('x-xsrf-token'),
                cookie: init.headers.get('cookie'),
                credentials: init.credentials,
            })
            if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: 100 }) })
            await readBody(init.body, init.signal)
            return response({ status: 201, body: { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: 3 } })
        },
        {
            authorize: async () => ({ bearer: null, cookie: 'XSRF-TOKEN=anti', antiforgery: 'anti', credentials: 'include' }),
        },
    )
    await handlers.handle('attach', { ...screen(), thread, count: 0, handle: picked.handle })
    const posted = calls.find((call) => call.method === 'POST')
    assert.equal(posted.authorization, null)
    assert.equal(posted.antiforgery, 'anti')
    assert.equal(posted.cookie, 'XSRF-TOKEN=anti')
    assert.equal(posted.credentials, 'include')
    handlers.dispose()
})

test('local limits and an unknown length past the limit never post', async () => {
    const calls = []
    const fetch = async (url, init) => {
        calls.push({ url, method: init.method })
        return response({ status: 200, body: rules({ maxFileBytes: 8 }) })
    }
    const oversized = pickedFile({ bytes: new Uint8Array(8), size: 2048, name: 'big.bin' })
    const unknown = pickedFile({ bytes: new Uint8Array(9), size: 0, name: 'later.bin', localId: 'local-2' })
    const picture = pickedFile({ bytes: new Uint8Array([1]), size: 1, name: 'wide.png', contentType: 'image/png', width: 32_000_001, height: 1, localId: 'local-3' })
    const { handlers } = clientFor(fetch)
    const tooBig = await handlers.handle('attach', { ...screen(), thread, count: 0, rules: rules(), handle: oversized.handle })
    const measured = await handlers.handle('attach', { ...screen(), thread, count: 0, handle: unknown.handle })
    const pixels = await handlers.handle('attach', {
        ...screen(),
        thread,
        count: 0,
        rules: rules({ modelReadsImages: true }),
        handle: picture.handle,
    })
    assert.equal(tooBig.refusal, 'too_large')
    assert.equal(measured.refusal, 'too_large')
    assert.match(pixels.problem, /32 million pixels/)
    assert.deepEqual(calls.map((call) => call.method), ['GET'])
    assert.equal(oversized.released(), 1)
    assert.equal(unknown.released(), 1)
    assert.equal(picture.released(), 1)
    handlers.dispose()
})

test('a refused upload, a redirect, and a stale screen do not keep a file', async () => {
    const calls = []
    const picked = pickedFile({ bytes: new Uint8Array([1, 2, 3, 4]) })
    const { handlers } = clientFor(async (url, init) => {
        calls.push(init.method)
        if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: 100 }) })
        await readBody(init.body, init.signal)
        return response({
            status: 422,
            type: 'application/problem+json',
            body: { title: 'Larger than this server takes.', refusal: 'too_large' },
        })
    })
    const refused = await handlers.handle('attach', { ...screen(), thread, count: 0, handle: picked.handle })
    assert.deepEqual(refused, { problem: 'Larger than this server takes.', refusal: 'too_large' })
    assert.equal(picked.released(), 1)

    const redirected = pickedFile({ bytes: new Uint8Array([1]), localId: 'local-2' })
    const redirecting = clientFor(async (url, init) => {
        if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: 100 }) })
        return response({ status: 302, type: 'text/plain', body: '' })
    })
    await assert.rejects(
        redirecting.handlers.handle('attach', { ...screen(), thread, count: 0, handle: redirected.handle }),
        /redirected/,
    )
    assert.equal(redirected.released(), 1)
    redirecting.handlers.dispose()

    const wrongAccount = pickedFile({ localId: 'local-3' })
    const hostile = clientFor(async () => {
        throw new Error('The file was sent.')
    })
    await assert.rejects(
        hostile.handlers.handle('attach', { ...screen(), account: 'other@example.com', thread, count: 0, handle: wrongAccount.handle }),
        /another account/,
    )
    await assert.rejects(
        hostile.handlers.handle('attach', { ...screen(), space: '99999999-9999-4999-8999-999999999999', thread, count: 0, handle: wrongAccount.handle }),
        /another space/,
    )
    hostile.setScope(scopeOf(1, '..'))
    await assert.rejects(
        hostile.handlers.handle('attach', { thread, count: 0, handle: wrongAccount.handle }),
        /another space/,
    )
    hostile.setScope(scopeOf(1, space, 'http://evil.example'))
    await assert.rejects(hostile.handlers.handle('attach', { thread, count: 0, handle: wrongAccount.handle }), /HTTPS/)
    assert.equal(wrongAccount.released(), 4)
    hostile.handlers.dispose()
    handlers.dispose()
    assert.deepEqual(calls, ['GET', 'POST'])
})

test('leaving the scope or cancelling cleans up a stored file and releases the handle', async () => {
    const deleted = []
    let handlers
    const bytes = new Uint8Array(attachmentReadBytes + 1)
    const moved = pickedFile({ bytes, localId: 'move' })
    const moving = clientFor(async (url, init) => {
        if (init.method === 'DELETE') {
            deleted.push(url)
            return response({ status: 204 })
        }
        if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: bytes.byteLength }) })
        await readBody(init.body, init.signal)
        moving.setScope(scopeOf(2))
        return response({ status: 201, body: { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: bytes.byteLength } })
    })
    await assert.rejects(
        moving.handlers.handle('attach', { ...screen(), thread, count: 0, handle: moved.handle }),
        /server changed/,
    )
    assert.equal(deleted.length, 1)
    assert.match(deleted[0], new RegExp(`/api/spaces/${space}/files/${fileId}$`))
    assert.equal(moved.released(), 1)
    moving.handlers.dispose()

    const skipped = []
    const partial = pickedFile({ bytes: new Uint8Array([1, 2]), localId: 'partial' })
    const incomplete = clientFor(async (url, init) => {
        if (init.method === 'DELETE') {
            skipped.push(url)
            return response({ status: 204 })
        }
        if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: 100 }) })
        return response({ status: 201, body: { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: 2 } })
    })
    await assert.rejects(
        incomplete.handlers.handle('attach', { ...screen(), thread, count: 0, handle: partial.handle }),
        /was not sent/,
    )
    assert.equal(skipped.length, 1)
    assert.equal(partial.released(), 1)
    incomplete.handlers.dispose()

    const cancelled = pickedFile({ bytes, localId: 'cancel' })
    const cancelling = clientFor(async (url, init) => {
        if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: bytes.byteLength }) })
        await init.body.next(init.signal)
        handlers.cancel('cancel')
        await init.body.next(init.signal)
        return response({ status: 201, body: { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: bytes.byteLength } })
    })
    handlers = cancelling.handlers
    await assert.rejects(
        handlers.handle('attach', { ...screen(), thread, count: 0, handle: cancelled.handle }),
        /cancelled/,
    )
    assert.equal(cancelled.released(), 1)
    handlers.dispose()
})

test('a scope reset aborts an upload that has not been stored', async () => {
    const bytes = new Uint8Array(attachmentReadBytes + 1)
    const picked = pickedFile({ bytes, localId: 'reset' })
    const host = clientFor(async (url, init) => {
        if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: bytes.byteLength }) })
        await init.body.next(init.signal)
        host.setScope(scopeOf(4))
        host.reset()
        await init.body.next(init.signal)
        return response({ status: 201, body: { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: bytes.byteLength } })
    })
    await assert.rejects(host.handlers.handle('attach', { ...screen(), thread, count: 0, handle: picked.handle }), /server changed/)
    assert.equal(picked.released(), 1)
    host.handlers.dispose()
})

test('an upload that never answers runs out of time', async () => {
    const picked = pickedFile({ bytes: new Uint8Array([1]) })
    const { handlers } = clientFor(
        async (url, init) => {
            if (init.method === 'GET') return response({ status: 200, body: rules({ maxFileBytes: 100 }) })
            return new Promise(() => {})
        },
        { timeoutMs: 50 },
    )
    await assert.rejects(handlers.handle('attach', { ...screen(), thread, count: 0, handle: picked.handle }), /ran out of time/)
    assert.equal(picked.released(), 1)
    handlers.dispose()
})

test('detach, preview, download, and html preview follow the file routes', async () => {
    const calls = []
    const png = 'iVBORw0KGgo='
    const downloaded = new Uint8Array([4, 5, 6])
    const { handlers } = clientFor(async (url, init) => {
        const body = typeof init.body === 'string' ? init.body : null
        calls.push({ url, method: init.method, body })
        if (url.endsWith('/native-preview')) return response({ status: 200, bytes: Buffer.from(JSON.stringify({ image: png })) })
        if (url.endsWith('/files/rules')) return response({ status: 200, body: { maxFileBytes: 100 } })
        if (url.includes('?download=true')) {
            return response({
                status: 200,
                type: 'text/plain',
                headers: { 'content-disposition': "attachment; filename*=UTF-8''notes%20a.md" },
                bytes: downloaded,
            })
        }
        if (url.endsWith('/preview/revoke')) return response({ status: 204 })
        if (url.endsWith('/preview')) {
            return response({
                status: 200,
                body: { address: `https://files.example.com/preview/file?grant=${grant}`, grant },
            })
        }
        if (init.method === 'DELETE') return response({ status: 204 })
        return response({ status: 404, type: 'text/plain', body: '' })
    }, { live: scopeOf(1, space, 'https://chat.example.com') })
    assert.equal(await handlers.handle('detach', { ...screen(), thread, file: fileId }), undefined)
    assert.equal(await handlers.handle('preview', { ...screen(), file: fileId, kind: 'image' }), `data:image/png;base64,${png}`)
    await assert.rejects(handlers.handle('preview', { ...screen(), file: fileId, project: 'project-1' }), /Choose a project of this space/)
    const saved = await handlers.download({ ...screen(), file: fileId })
    assert.equal(saved.name, 'notes a.md')
    assert.equal(saved.disposition, 'attachment')
    assert.deepEqual(saved.bytes, downloaded)
    const blocked = await handlers.mintHtmlPreview({ ...screen(), file: fileId })
    assert.equal(blocked.problem.length > 0, true)
    assert.equal('address' in blocked, false)
    assert.equal(calls.some((call) => call.url.endsWith('/preview/revoke') && call.body === JSON.stringify({ grant })), true)
    handlers.dispose()

    const safeOrigin = 'https://chat.example.com'
    const safeCalls = []
    const safe = clientFor(
        async (url, init) => {
            safeCalls.push({ url, method: init.method })
            return response({
                status: 200,
                body: { address: `https://preview.example.org/preview/file?grant=${grant}`, grant },
            })
        },
        { live: scopeOf(1, space, safeOrigin) },
    )
    const opened = await safe.handlers.mintHtmlPreview({ account: 'ada@example.com', space, file: fileId })
    assert.deepEqual(opened, { address: `https://preview.example.org/preview/file?grant=${grant}`, grant })
    assert.equal(safeCalls.some((call) => call.url.endsWith('/preview/revoke')), false)
    safe.handlers.dispose()

    let byteReads = 0
    const html = clientFor(async (url) => {
        if (url.endsWith('/files/rules')) return response({ status: 200, body: { maxFileBytes: 100 } })
        const body = response({
            status: 200,
            type: 'text/html',
            headers: { 'content-type': 'text/html', 'content-disposition': 'inline' },
            bytes: new Uint8Array([1]),
        })
        const read = body.bytes
        body.bytes = async (limit, signal) => {
            byteReads += 1
            return read(limit, signal)
        }
        return body
    })
    await assert.rejects(html.handlers.download({ ...screen(), file: fileId }), /cannot be shown/)
    assert.equal(byteReads, 0)
    html.handlers.dispose()

    const capped = clientFor(async (url) => {
        if (url.endsWith('/files/rules')) return response({ status: 200, body: { maxFileBytes: 4 } })
        return response({
            status: 200,
            type: 'application/octet-stream',
            headers: { 'content-type': 'application/octet-stream', 'content-length': '10', 'content-disposition': 'attachment' },
            bytes: new Uint8Array(10),
        })
    })
    await assert.rejects(capped.handlers.download({ ...screen(), file: fileId }), (error) => {
        assert.equal(error.status, 413)
        assert.equal(error.refusal, 'too_large')
        return true
    })
    capped.handlers.dispose()
    assert.match(calls.find((call) => call.method === 'DELETE').url, /\/files\/33333333-3333-4333-8333-333333333333$/)
})

test('native PDF pages preserve scans and empty pages', () => {
    const image = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
    const scan = { number: 1, text: '', image }
    const pages = [scan, { number: '2', text: 'Second page' }, { number: 3, text: '', image: null }]
    assert.deepEqual(chatPreview({ pages }).pages, [
        { image: 'data:image/png;base64,' + image, aspectRatio: 1, text: '' },
        { text: 'Second page' }, { text: '' },
    ])
})

test('native preview refusal zero and every other non-null refusal suppress all supplied content', () => {
    for (const refusal of [0, 1, 2, 3, 'tooLarge', 'tooComplex', 'unsupported', 'malformed', false, '']) {
        assert.equal(chatPreview({ refusal, pages: [{ number: 1, text: 'Hidden' }] }), null)
        assert.equal(chatPreview({ refusal, markdown: 'Hidden' }), null)
        assert.equal(chatPreview({ refusal, image: 'iVBORw0KGgo=' }), null)
    }
    assert.deepEqual(chatPreview({ refusal: null, markdown: 'Visible' }), { text: 'Visible', cut: false })
})

test('native PDF previews reject malformed and oversized page content', () => {
    const image = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
    const scan = { number: 1, text: '', image }
    const wide = Buffer.from(image, 'base64')
    wide.writeUInt32BE(4_000_001, 16)
    for (const value of ['<svg/>', 'https://sample.invalid']) {
        assert.throws(() => chatPreview({ pages: [{ ...scan, image: value }] }), /could not be read/)
    }
    for (const value of [wide.toString('base64'), 'A'.repeat(1400000)]) {
        assert.equal(chatPreview({ pages: [{ ...scan, image: value }] }), null)
    }
    assert.equal(chatPreview({ pages: [{ number: 2, text: 'Wrong page' }] }), null)
    assert.equal(chatPreview({ pages: [{ number: 1, text: 'x'.repeat(16385) }] }), null)
    assert.equal(chatPreview({ pages: Array.from({ length: 11 }, (_, i) => ({ number: i + 1, text: '' })) }), null)
})

test('only the isolated grant endpoint can be framed, with no extras or app-site aliases', () => {
    const base = 'https://sample.invalid'
    for (const address of [
        base + '/other?grant=' + grant, base + '/preview/file?grant=' + grant + '&extra=1',
        base + '/preview/file?grant=' + grant + '#section', 'https://sub.chat.example.com./preview/file?grant=' + grant,
        'https://user@sample.invalid/preview/file?grant=' + grant,
    ]) assert.equal(isolatedPreview('https://chat.example.com', address, grant), null)
})
