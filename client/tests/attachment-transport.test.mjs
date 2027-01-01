import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createDroverClient } from '../src/api.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { memoryStore } from '../src/session.ts'

const password = 'correct-horse-battery'
const space = '11111111-1111-4111-8111-111111111111'
const otherSpace = '44444444-4444-4444-8444-444444444444'
const thread = '22222222-2222-4222-8222-222222222222'
const fileId = '33333333-3333-4333-8333-333333333333'
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: otherSpace, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function raw(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => resolve(Buffer.concat(chunks)))
        req.on('error', reject)
    })
}

function json(req) {
    return raw(req).then((body) => {
        const text = body.toString()
        return text ? JSON.parse(text) : undefined
    })
}

function send(res, status, value, { type = 'application/json', headers = {} } = {}) {
    res.writeHead(status, { 'content-type': type, ...headers })
    res.end(typeof value === 'string' || Buffer.isBuffer(value) ? value : JSON.stringify(value))
}


async function signedIn(server, extras = {}) {
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        files: extras.files,
        timeoutMs: extras.timeoutMs,
        ...extras.options,
    })
    await request('login', { address: server.origin, email: user.email, password })
    return request
}

function fileServer(extra = {}) {
    const seen = []
    return listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const record = { method: req.method, path: url.pathname + url.search, headers: req.headers }
        if (url.pathname === '/api/antiforgery') {
            seen.push(record)
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
            record.payload = await json(req)
            seen.push(record)
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/native/session') {
            seen.push(record)
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (req.headers.authorization !== 'Bearer access-1') {
            seen.push(record)
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname === `/api/spaces/${space}/threads/${thread}/attachment-rules`) {
            seen.push(record)
            send(res, 200, extra.rules ?? { maxFileBytes: 1024, maxFilesPerMessage: 2, modelReadsImages: true, hasSandbox: true })
            return
        }
        if (url.pathname === `/api/spaces/${space}/threads/${thread}/files` && req.method === 'POST') {
            record.body = await raw(req)
            seen.push(record)
            if (extra.onUpload) return extra.onUpload(req, res, record)
            send(res, 201, {
                id: fileId,
                name: url.searchParams.get('name'),
                contentType: 'text/plain',
                kind: 'text',
                size: record.body.byteLength,
            })
            return
        }
        if (url.pathname === `/api/spaces/${space}/files/${fileId}` && req.method === 'DELETE') {
            seen.push(record)
            send(res, 204, '')
            return
        }
        if (url.pathname === `/api/spaces/${space}/files/${fileId}/native-preview`) {
            seen.push(record)
            send(res, 200, extra.preview ?? { markdown: 'Hello' })
            return
        }
        if (url.pathname === `/api/spaces/${space}/files/rules`) {
            seen.push(record)
            send(res, 200, { maxFileBytes: extra.maxFileBytes ?? 1024 })
            return
        }
        if (url.pathname === `/api/spaces/${space}/files/${fileId}` && url.searchParams.get('download') === 'true') {
            seen.push(record)
            send(res, 200, extra.download ?? Buffer.from('abc'), {
                type: 'text/plain',
                headers: { 'content-disposition': "attachment; filename*=UTF-8''notes%20a.md" },
            })
            return
        }
        if (url.pathname === '/api/session') {
            seen.push(record)
            send(res, 200, user)
            return
        }
        seen.push(record)
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    }).then((server) => ({ ...server, seen }))
}

test('attach, detach, preview, and download stay on the shared transport', async () => {
    for (const action of ['attach', 'detach', 'preview']) assert.equal(implementedActions.includes(action), true)
    const picked = bytesHandle({ localId: 'pick-1', name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]), contentType: 'text/plain' })
    let picks = 0
    const saved = []
    const server = await fileServer()
    const request = await signedIn(server, {
        files: {
            async pick() {
                picks += 1
                return picked
            },
            async save(file) {
                saved.push(file)
            },
        },
    })
    const scope = { account: user.email, space }
    try {
        const events = []
        const attached = await request('attach', { ...scope, thread, count: 0, ticket: 7 }, (event) => events.push(event))
        assert.equal(picks, 1)
        assert.deepEqual(attached, {
            id: fileId,
            name: 'notes.txt',
            contentType: 'text/plain',
            kind: 'text',
            size: 3,
        })
        assert.equal(events.some((event) => event.kind === 'upload' && event.sent === 3 && event.total === 3), true)
        const posted = server.seen.find((call) => call.method === 'POST' && call.path.includes('/files?'))
        assert.equal(posted.path, `/api/spaces/${space}/threads/${thread}/files?name=notes.txt`)
        assert.equal(posted.headers['content-type'], 'application/octet-stream')
        assert.equal(posted.headers.authorization, 'Bearer access-1')
        assert.deepEqual(posted.body, Buffer.from([1, 2, 3]))

        assert.equal(await request('detach', { ...scope, file: fileId }), undefined)
        assert.deepEqual(await request('preview', { ...scope, file: fileId, kind: 'text' }), { text: 'Hello', cut: false })

        const client = createDroverClient({
            mode: 'device',
            store: memoryStore(),
            files: {
                async pick() {
                    return null
                },
                async save(file) {
                    saved.push(file)
                },
            },
        })
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, space)
        const downloaded = await client.downloadAttachment(fileId)
        assert.equal(downloaded.name, 'notes a.md')
        assert.deepEqual(downloaded.bytes, new Uint8Array([97, 98, 99]))
        assert.equal(saved.at(-1).name, 'notes a.md')
        assert.equal('authorize' in client, false)
        assert.equal('request' in client, false)
    } finally {
        await server.close()
    }
})

test('a cancelled picker returns null and sign-out never posts a file', async () => {
    const server = await fileServer()
    try {
        const cancelled = await signedIn(server, {
            files: {
                async pick() {
                    return null
                },
            },
        })
        assert.equal(await cancelled('attach', { account: user.email, space, thread, count: 0 }), null)

        const closed = createApiTransport({
            mode: 'device',
            store: memoryStore(),
            files: {
                async pick() {
                    return bytesHandle({ name: 'notes.txt', bytes: new Uint8Array([1]) })
                },
            },
        })
        await closed('login', { address: server.origin, email: user.email, password })
        await closed('logout')
        await assert.rejects(closed('attach', { account: user.email, space, thread, count: 0 }), /Sign in before continuing/)
        assert.equal(server.seen.some((call) => call.path.includes('/files')), false)
    } finally {
        await server.close()
    }
})

test('upload refusal, abort, and a space switch stay scoped', async () => {
    const refused = await fileServer({
        onUpload(_req, res) {
            send(res, 422, { title: 'Larger than this server takes.', refusal: 'too_large' }, { type: 'application/problem+json' })
        },
    })
    try {
        const request = await signedIn(refused, {
            files: {
                async pick() {
                    return bytesHandle({ name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]) })
                },
            },
        })
        assert.deepEqual(await request('attach', { account: user.email, space, thread, count: 0 }), {
            problem: 'Larger than this server takes.',
            refusal: 'too_large',
        })
    } finally {
        await refused.close()
    }

    let releaseUpload = () => {}
    const slow = await fileServer({
        async onUpload(_req, res) {
            await new Promise((resolve) => {
                releaseUpload = resolve
            })
            send(res, 201, { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: 3 })
        },
    })
    const client = createDroverClient({
        mode: 'device',
        store: memoryStore(),
        timeoutMs: 5_000,
    })
    try {
        client.bind(slow.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, space)
        const uploading = client.chatAttachment('attach', {
            account: user.email,
            space,
            thread,
            count: 0,
            handle: bytesHandle({ localId: 'slow', name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]) }),
        })
        await new Promise((resolve) => setTimeout(resolve, 20))
        client.cancelAttachment('slow')
        releaseUpload()
        await assert.rejects(uploading, /cancelled/)

        const switching = client.chatAttachment('attach', {
            account: user.email,
            space,
            thread,
            count: 0,
            handle: bytesHandle({ localId: 'switch', name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]) }),
        })
        await new Promise((resolve) => setTimeout(resolve, 20))
        client.useSpace(user.email, otherSpace)
        releaseUpload()
        await assert.rejects(switching, /server changed|cancelled/)
        const deleted = slow.seen.filter((call) => call.method === 'DELETE')
        for (const call of deleted) assert.match(call.path, new RegExp(`/api/spaces/${space}/files/${fileId}$`))
    } finally {
        releaseUpload()
        await slow.close()
    }
})

test('an invalid project and a download past the cap fail without keeping bytes', async () => {
    const server = await fileServer({ maxFileBytes: 2, download: Buffer.from('abcd') })
    const client = createDroverClient({
        mode: 'device',
        store: memoryStore(),
    })
    try {
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, space)
        await assert.rejects(client.chatAttachment('preview', { file: fileId, project: 'project-1' }), /Choose a project of this space/)
        await assert.rejects(client.downloadAttachment(fileId), (error) => {
            assert.equal(error.status, 413)
            assert.equal(error.refusal, 'too_large')
            return true
        })
        await assert.rejects(
            createApiTransport({ mode: 'device', store: memoryStore() })('attach', { account: user.email, space, thread, count: 0 }),
            /Sign in before continuing|Choose an account|Choose a file/,
        )
    } finally {
        await server.close()
    }
})

test('chat save hands only bounded original bytes to the host and reports a file id to the screen', async () => {
    const server = await fileServer({ download: Buffer.from([0, 255, 32]) })
    const args = { account: user.email, space, file: fileId }
    const saved = []
    try {
        const unsupported = await signedIn(server)
        await assert.rejects(unsupported('saveAttachment', args), /cannot save/)
        await assert.rejects(unsupported('openHtmlPreview', args), /cannot preview/)
        assert.equal(server.seen.some(entry => entry.path.includes('/files/')), false)
        const request = await signedIn(server, {
            files: { async save(file) { saved.push(file) }, async pick() { assert.fail() } },
        })
        assert.deepEqual(await request('saveAttachment', args), { fileId })
        assert.deepEqual(saved, [{ name: 'notes a.md', contentType: 'text/plain', bytes: new Uint8Array([0, 255, 32]) }])
        await assert.rejects(request('saveAttachment', { ...args, space: otherSpace }), /another space/)
        await assert.rejects(request('saveAttachment', { ...args, project: thread }), /cannot save/)
        const controller = new AbortController()
        controller.abort()
        await assert.rejects(request('saveAttachment', { ...args, signal: controller.signal }), /cancelled/)
        assert.equal(saved.length, 1)
        assert.deepEqual(await request('preview', { ...args, project: thread }), { text: 'Hello', cut: false })
    } finally {
        await server.close()
    }
})

test('the first file starts a personal chat only after a successful pick', async () => {
    const server = await fileServer()
    let pick
    const request = await signedIn(server, { files: { async pick() { return pick } } })
    let starts = 0
    const args = { account: user.email, space, thread: '', count: 0, async start() {
        starts++
        return thread
    } }
    try {
        pick = null
        assert.equal(await request('attach', args), null)
        assert.equal(starts, 0)
        pick = bytesHandle({ localId: 'pick-1', name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]), contentType: 'text/plain' })
        const file = await request('attach', args)
        assert.equal(file.id, fileId)
        assert.equal(starts, 1)
        assert.ok(server.seen.some(call => call.path === `/api/spaces/${space}/threads/${thread}/files?name=notes.txt`))
    } finally {
        await server.close()
    }
})

test('a space switch during paste staging releases the file before preview or upload', async () => {
    const server = await fileServer()
    const previews = []
    let releases = 0
    const client = createDroverClient({
        mode: 'device',
        store: memoryStore(),
        files: {
            async pick({ onThumbnail }) {
                client.useSpace(user.email, otherSpace)
                onThumbnail?.('sample preview')
                return {
                    ...bytesHandle({ name: 'sample.png', bytes: new Uint8Array([1]) }),
                    release() { releases++ },
                }
            },
        },
    })
    try {
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, space)
        await assert.rejects(client.chatAttachment('attach', {
            account: user.email, space, thread, count: 0, ticket: 1,
            onThumbnail: uri => previews.push(uri),
        }), /session changed/)
        assert.equal(releases, 1)
        assert.deepEqual(previews, [])
        assert.equal(server.seen.some(call => call.path.includes('/files')), false)
    } finally {
        await server.close()
    }
})
