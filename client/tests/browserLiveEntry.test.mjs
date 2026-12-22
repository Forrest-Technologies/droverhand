import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createBrowserEntryTransport, browserDraftStore } from '../src/browserLiveEntry.ts'
import { createBrowserFetch } from '../src/browserFetch.ts'
import { readBrowserAntiforgery } from '../src/browserAntiforgery.ts'
import { browserFileName, composerTransfers, createBrowserFileOperations } from '../src/browserFiles.ts'
import { followRun } from '../src/sse.ts'
import { refreshKey } from '../src/session.ts'

const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [{ id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }],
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

function body(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => {
            const text = Buffer.concat(chunks).toString('utf8')
            resolve(text ? JSON.parse(text) : undefined)
        })
        req.on('error', reject)
    })
}

test('browser entry fails closed without a page origin or fetch', () => {
    assert.throws(() => createBrowserEntryTransport(), /page origin/)
    const original = globalThis.fetch
    globalThis.fetch = undefined
    try {
        assert.throws(() => createBrowserEntryTransport({ pageOrigin: 'https://app.example' }), /Browser HTTP is unavailable/)
    } finally {
        globalThis.fetch = original
    }
})

test('browser fetch stays on the page origin and sends cookies without a bearer', async () => {
    const seen = []
    const fetch = createBrowserFetch({
        pageOrigin: 'https://app.example',
        fetch: async (url, init) => {
            seen.push({ url, credentials: init.credentials, cookie: init.headers.get('cookie'), authorization: init.headers.get('authorization') })
            return {
                ok: true,
                status: 204,
                type: 'basic',
                headers: { get: () => null },
                text: async () => '',
            }
        },
    })
    await fetch('https://app.example/api/session', {
        method: 'GET',
        headers: new Headers({ Cookie: 'secret=1', Authorization: 'Bearer stolen' }),
        redirect: 'manual',
        credentials: 'omit',
        signal: new AbortController().signal,
    })
    assert.equal(seen[0].credentials, 'omit')
    assert.equal(seen[0].cookie, null)
    assert.equal(seen[0].authorization, null)
    await fetch('https://app.example/api/session', {
        method: 'GET',
        headers: new Headers({ Cookie: 'secret=1', Authorization: 'Bearer stolen' }),
        redirect: 'manual',
        credentials: 'include',
        signal: new AbortController().signal,
    })
    assert.equal(seen[1].credentials, 'include')
    assert.equal(seen[1].cookie, null)
    assert.equal(seen[1].authorization, null)
    await assert.rejects(
        () =>
            fetch('https://other.example/api/session', {
                method: 'GET',
                headers: new Headers(),
                redirect: 'manual',
                credentials: 'include',
                signal: new AbortController().signal,
            }),
        /selected DroverHand server/,
    )
})

test('a chat send gets an idempotency key without crypto.randomUUID', async () => {
    const saved = Object.getOwnPropertyDescriptor(globalThis, 'crypto')
    Object.defineProperty(globalThis, 'crypto', { value: {}, configurable: true })
    try {
        const seen = []
        const fetch = createBrowserFetch({
            pageOrigin: 'https://app.example',
            fetch: async (url, init) => {
                seen.push({ url, key: init.headers.get('Idempotency-Key') })
                return {
                    ok: true,
                    status: 204,
                    type: 'basic',
                    headers: { get: () => null },
                    text: async () => '',
                }
            },
        })
        await fetch('https://app.example/api/spaces/11111111-1111-1111-1111-111111111111/threads/22222222-2222-2222-2222-222222222222/messages', {
            method: 'POST',
            headers: new Headers(),
            redirect: 'manual',
            credentials: 'include',
            signal: new AbortController().signal,
        })
        assert.equal(seen.length, 1)
        assert.match(seen[0].key, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i)
        assert.notEqual(seen[0].key, '00000000-0000-0000-0000-000000000000')
    } finally {
        if (saved) Object.defineProperty(globalThis, 'crypto', saved)
    }
})

test('browser antiforgery reads XSRF-TOKEN only for the page origin', () => {
    const read = readBrowserAntiforgery({
        pageOrigin: 'https://app.example',
        readCookie: () => 'Session=abc; XSRF-TOKEN=token%2F1; Other=2',
    })
    assert.equal(read('https://app.example'), 'token/1')
    assert.equal(read('https://other.example'), null)
})

test('browser sign-in uses same-origin cookies and the antiforgery header', async () => {
    const seen = []
    const server = await listen(async (req, res) => {
        const payload = req.method === 'GET' || req.method === 'HEAD' ? undefined : await body(req)
        seen.push({
            method: req.method,
            path: req.url,
            antiforgery: req.headers['x-xsrf-token'] ?? null,
            authorization: req.headers.authorization ?? null,
            cookie: req.headers.cookie ?? null,
        })
        if (req.url === '/api/antiforgery') {
            res.writeHead(204, { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' })
            res.end()
            return
        }
        if (req.url === '/api/sign-in') {
            res.writeHead(200, { 'content-type': 'application/json', 'set-cookie': 'Session=browser; Path=/' })
            res.end(JSON.stringify(user))
            return
        }
        if (req.url === '/api/session') {
            res.writeHead(200, { 'content-type': 'application/json' })
            res.end(JSON.stringify(user))
            return
        }
        res.writeHead(404)
        res.end()
        void payload
    })
    try {
        const store = browserDraftStore()
        const jar = new Map()
        const transport = createBrowserEntryTransport({
            pageOrigin: server.origin,
            store,
            readCookie: () => 'XSRF-TOKEN=anti',
            fetch: async (url, init) => {
                const headers = new Headers(init.headers)
                if (jar.size) headers.set('cookie', [...jar].map(([name, value]) => `${name}=${value}`).join('; '))
                const response = await fetch(url, { ...init, headers })
                for (const cookie of response.headers.getSetCookie?.() ?? []) {
                    const pair = cookie.split(';', 1)[0]
                    const eq = pair.indexOf('=')
                    if (eq > 0) jar.set(pair.slice(0, eq), pair.slice(eq + 1))
                }
                return response
            },
        })
        assert.equal(await transport('address'), server.origin)
        const person = await transport('login', {
            address: server.origin,
            email: user.email,
            password: 'correct-horse-battery',
        })
        assert.equal(person.account, user.email)
        const signIn = seen.find((call) => call.path === '/api/sign-in')
        assert.equal(signIn.antiforgery, 'anti')
        assert.equal(signIn.authorization, null)
        await assert.rejects(() => store.set(refreshKey(server.origin), 'refresh-token'), /does not store a device session/)
        await assert.rejects(
            () => transport('login', { address: 'https://other.example', email: user.email, password: 'x' }),
            /browser stays/,
        )
    } finally {
        await server.close()
    }
})

test('browser attach uses the live entry file picker', async () => {
    const server = await listen(async (req, res) => {
        if (req.url === '/api/antiforgery') {
            res.writeHead(204, { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' })
            res.end()
            return
        }
        if (req.url === '/api/sign-in' || req.url === '/api/session') {
            res.writeHead(200, { 'content-type': 'application/json' })
            res.end(JSON.stringify(user))
            return
        }
        res.writeHead(404)
        res.end()
    })
    try {
        let picks = 0
        const transport = createBrowserEntryTransport({
            pageOrigin: server.origin,
            store: browserDraftStore(),
            readCookie: () => 'XSRF-TOKEN=anti',
            pick: async () => {
                picks += 1
                return null
            },
            fetch: async (url, init) => fetch(url, init),
        })
        await transport('login', {
            address: server.origin,
            email: user.email,
            password: 'correct-horse-battery',
        })
        assert.equal(await transport('attach', { account: user.email, space: 'space-a', thread: 'thread-a', count: 0 }), null)
        assert.equal(picks, 1)
    } finally {
        await server.close()
    }
})

test('browser project file upload sends a bounded binary body over HTTP/1.1 without duplex or retries', async () => {
    const spaceA = '11111111-1111-4111-8111-111111111111'
    const spaceB = '22222222-2222-4222-8222-222222222222'
    const projectId = '33333333-3333-4333-8333-333333333333'
    const fileId = '44444444-4444-4444-8444-444444444444'
    const browserUser = {
        userId: 'user-1',
        email: 'ada@example.com',
        displayName: 'Ada',
        spaces: [
            { id: spaceA, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
            { id: spaceB, kind: 'team', name: 'Beta', slug: 'beta', role: 'owner' },
        ],
    }
    const payload = Uint8Array.from([0x00, 0xff, 0x80, 0x53, 0x61, 0x6d, 0x70, 0x6c, 0x65, 0x0a])
    let mode = 'ok'
    const uploads = []
    const fetchInits = []

    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            res.writeHead(204, { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' })
            res.end()
            return
        }
        if (url.pathname === '/api/sign-in' || url.pathname === '/api/session') {
            res.writeHead(200, { 'content-type': 'application/json', 'set-cookie': 'Session=browser; Path=/' })
            res.end(JSON.stringify(browserUser))
            return
        }
        if (url.pathname === `/api/spaces/${spaceA}/files/rules`) {
            res.writeHead(200, { 'content-type': 'application/json' })
            res.end(JSON.stringify({ maxFileBytes: 1024 }))
            return
        }
        if (url.pathname === `/api/spaces/${spaceB}/projects` && req.method === 'GET') {
            res.writeHead(200, { 'content-type': 'application/json' })
            res.end('[]')
            return
        }
        if (url.pathname === `/api/spaces/${spaceA}/projects/${projectId}/files` && req.method === 'POST') {
            const chunks = []
            for await (const chunk of req) chunks.push(chunk)
            const received = Buffer.concat(chunks)
            uploads.push({
                path: url.pathname + url.search,
                contentType: req.headers['content-type'],
                contentLength: req.headers['content-length'],
                xsrf: req.headers['x-xsrf-token'],
                authorization: req.headers.authorization ?? null,
                cookie: req.headers.cookie ?? null,
                bytes: received,
            })
            if (mode === 'redirect') {
                res.writeHead(302, { location: '/api/other' })
                res.end()
                return
            }
            if (mode === 'fail') {
                res.writeHead(500, { 'content-type': 'application/problem+json' })
                res.end(JSON.stringify({ title: 'Upload storage failed.' }))
                return
            }
            res.writeHead(201, { 'content-type': 'application/json' })
            res.end(
                JSON.stringify({
                    file: {
                        id: fileId,
                        name: url.searchParams.get('name'),
                        contentType: 'application/octet-stream',
                        kind: 'other',
                        size: received.byteLength,
                    },
                    uploadedAt: '2026-12-19T12:00:00Z',
                }),
            )
            return
        }
        res.writeHead(404)
        res.end()
    })

    try {
        const jar = new Map()
        const makeFile = (name, bytes) => ({
            name,
            size: bytes.byteLength,
            type: 'application/octet-stream',
            slice(start, end) {
                return { arrayBuffer: async () => bytes.slice(start, end).buffer }
            },
        })
        let nextFile = makeFile('sample-upload.bin', payload)
        const transport = createBrowserEntryTransport({
            pageOrigin: server.origin,
            store: browserDraftStore(),
            readCookie: () => 'XSRF-TOKEN=anti',
            pick: async ({ purpose }) => {
                assert.equal(purpose, 'project')
                return nextFile
            },
            fetch: async (url, init) => {
                fetchInits.push({
                    url,
                    method: init.method,
                    bodyIsUint8Array: init.body instanceof Uint8Array,
                    hasDuplex: 'duplex' in init && init.duplex !== undefined,
                    redirect: init.redirect,
                    credentials: init.credentials,
                })
                const headers = new Headers(init.headers)
                if (jar.size) headers.set('cookie', [...jar].map(([name, value]) => `${name}=${value}`).join('; '))
                const response = await fetch(url, { ...init, headers })
                for (const cookie of response.headers.getSetCookie?.() ?? []) {
                    const pair = cookie.split(';', 1)[0]
                    const eq = pair.indexOf('=')
                    if (eq > 0) jar.set(pair.slice(0, eq), pair.slice(eq + 1))
                }
                return response
            },
        })
        await transport('login', {
            address: server.origin,
            email: browserUser.email,
            password: 'correct-horse-battery',
        })

        // 1. Successful bounded binary upload over HTTP/1.1.
        const uploaded = await transport('uploadProjectFile', {
            account: browserUser.email,
            space: spaceA,
            project: projectId,
        })
        assert.equal(uploaded.file.id, fileId)
        assert.equal(uploaded.file.name, 'sample-upload.bin')
        assert.equal(uploaded.file.size, payload.byteLength)
        assert.equal(uploads.length, 1)
        assert.equal(uploads[0].path, `/api/spaces/${spaceA}/projects/${projectId}/files?name=sample-upload.bin`)
        assert.equal(uploads[0].contentType, 'application/octet-stream')
        assert.equal(uploads[0].contentLength, String(payload.byteLength))
        assert.equal(uploads[0].xsrf, 'anti')
        assert.equal(uploads[0].authorization, null)
        assert.match(uploads[0].cookie ?? '', /Session=browser/)
        assert.deepEqual([...uploads[0].bytes], [...payload])

        const postInit = fetchInits.find((entry) => entry.method === 'POST' && entry.url.includes('/projects/'))
        assert.equal(postInit.bodyIsUint8Array, true)
        assert.equal(postInit.hasDuplex, false)
        assert.equal(postInit.redirect, 'manual')
        assert.equal(postInit.credentials, 'include')

        // 2. Redirect is refused (not followed) and not retried.
        mode = 'redirect'
        await assert.rejects(
            () => transport('uploadProjectFile', { account: browserUser.email, space: spaceA, project: projectId }),
            /redirected/,
        )
        assert.equal(uploads.length, 2)

        // 3. Server 500 failure is not retried.
        mode = 'fail'
        await assert.rejects(
            () => transport('uploadProjectFile', { account: browserUser.email, space: spaceA, project: projectId }),
            /Upload storage failed/,
        )
        assert.equal(uploads.length, 3)

        // 4. Tenant/space switch mid-read aborts before posting to either space.
        mode = 'ok'
        let releaseRead
        let readStarted
        const started = new Promise((resolve) => {
            readStarted = resolve
        })
        nextFile = {
            name: 'scoped-sample.bin',
            size: payload.byteLength,
            type: 'application/octet-stream',
            slice(start, end) {
                return {
                    arrayBuffer: () =>
                        new Promise((resolve) => {
                            readStarted()
                            releaseRead = () => resolve(payload.slice(start, end).buffer)
                        }),
                }
            },
        }
        const switching = transport('uploadProjectFile', {
            account: browserUser.email,
            space: spaceA,
            project: projectId,
        })
        const rejected = assert.rejects(switching, /server changed|cancelled/)
        await started
        await transport('projects', { account: browserUser.email, space: spaceB })
        releaseRead()
        await rejected
        assert.equal(uploads.length, 3)

        // 5. Server file limit refuses oversized file before posting.
        nextFile = makeFile('too-large.bin', new Uint8Array(2048))
        await assert.rejects(
            () => transport('uploadProjectFile', { account: browserUser.email, space: spaceA, project: projectId }),
            /larger than the most this server takes/,
        )
        assert.equal(uploads.length, 3)
    } finally {
        await server.close()
    }
})

test('browser fetch feeds the shared SSE reader', async () => {
    const frames = [
        'id: 1\nevent: run.delta\ndata: {"seq":1,"runId":"run-1","type":"run.delta","data":"{\\"text\\":\\"Hi\\"}"}\n\n',
        'id: 2\nevent: run.completed\ndata: {"seq":2,"runId":"run-1","type":"run.completed","data":"{\\"status\\":\\"completed\\"}"}\n\n',
    ]
    const server = await listen(async (req, res) => {
        res.writeHead(200, { 'content-type': 'text/event-stream' })
        for (const frame of frames) res.write(frame)
        res.end()
    })
    try {
        const fetch = createBrowserFetch({ pageOrigin: server.origin })
        const seen = []
        const end = await followRun({
            rootRunId: 'run-1',
            afterSeq: 0,
            signal: new AbortController().signal,
            open: (lastSeq, signal) =>
                fetch(`${server.origin}/api/spaces/space-a/runs/run-1/events`, {
                    method: 'GET',
                    headers: new Headers({ Accept: 'text/event-stream', 'Last-Event-ID': String(lastSeq) }),
                    redirect: 'manual',
                    credentials: 'include',
                    signal,
                }),
            readRun: async () => null,
            onEvent: (event) => seen.push(event.type),
            onConnection: () => {},
        })
        assert.deepEqual(seen, ['run.delta', 'run.completed'])
        assert.equal(end.status, 'completed')
    } finally {
        await server.close()
    }
})

test('browser files refuse path names and read in bounded chunks', async () => {
    assert.equal(browserFileName('../secret.txt'), null)
    assert.equal(browserFileName('folder/notes.txt'), null)
    assert.equal(browserFileName('notes.txt'), 'notes.txt')
    const bytes = new Uint8Array(70_000).fill(7)
    const files = createBrowserFileOperations({
        pick: async () => ({
            name: 'notes.bin',
            size: bytes.byteLength,
            type: 'application/octet-stream',
            slice(start, end) {
                return { arrayBuffer: async () => bytes.slice(start, end).buffer }
            },
        }),
    })
    const picked = await files.pick({ purpose: 'attachment' })
    assert.equal(picked.name, 'notes.bin')
    const chunks = []
    for await (const chunk of picked.read(new AbortController().signal)) chunks.push(chunk.byteLength)
    assert.deepEqual(chunks, [65_536, 4_464])
    picked.release()
    await assert.rejects(async () => {
        for await (const _chunk of picked.read(new AbortController().signal)) {
            // released handles stay closed
        }
    }, /no longer available/)
    const refused = await createBrowserFileOperations({
        pick: async () => ({
            name: '..\\windows.ini',
            size: 4,
            slice() {
                return { arrayBuffer: async () => new ArrayBuffer(0) }
            },
        }),
    }).pick({ purpose: 'attachment' })
    assert.equal(refused.problem, 'This file name cannot be sent.')
})

test('the browser entry does not load the managed gateway', () => {
    const root = resolve(import.meta.dirname, '..')
    const entry = readFileSync(resolve(root, 'index.browser.js'), 'utf8')
    const transport = readFileSync(resolve(root, 'src/browserLiveEntry.ts'), 'utf8')
    const bridge = readFileSync(resolve(root, 'src/bridge.web.ts'), 'utf8')
    assert.match(entry, /createBrowserEntryTransport/)
    assert.match(entry, /createBrowserFileOperations/)
    assert.match(entry, /runApplication\('Drover'/)
    assert.match(entry, /getElementById\('root'\)/)
    assert.doesNotMatch(entry, /pilotRequest/)
    assert.doesNotMatch(transport, /pilotRequest/)
    assert.doesNotMatch(transport, /NativeModules/)
    assert.doesNotMatch(bridge, /NativeModules/)
    assert.doesNotMatch(bridge, /pilotRequest/)
})

test('composer tickets are synchronous, single use, and cannot reopen a picker or cross drafts', async () => {
    const host = createBrowserFileOperations({ pick: async () => assert.fail('unexpected picker') })
    const field = new EventTarget()
    const sample = new File(['Sample contents'], 'sample.txt', { type: 'text/plain' })
    function paste(files) {
        const event = new Event('paste', { cancelable: true })
        event.clipboardData = { files, types: files.length ? ['Files'] : ['text/plain'] }
        return field.dispatchEvent(event)
    }
    let ticket, claimed, problem
    const remove = composerTransfers((id, error) => {
        problem = error
        if (id === undefined) return
        if (ticket) claimed = host.pick({ ticket: id, purpose: 'attachment' })
        ticket = id
    }, field)
    assert.equal(paste([]), true)
    assert.equal(paste([sample, sample]), false)
    assert.match(problem, /one file/)
    assert.equal(paste([sample]), false)
    assert.ok((await host.pick({ ticket, purpose: 'attachment' })).problem)
    assert.equal(paste([sample]), false)
    const handle = await claimed
    assert.equal(handle.name, sample.name)
    assert.ok((await host.pick({ ticket, purpose: 'attachment' })).problem)
    const chunks = await Array.fromAsync(handle.read(new AbortController().signal))
    assert.equal(Buffer.concat(chunks).toString(), 'Sample contents')
    handle.release()
    remove()
    assert.equal(paste([sample]), true)
})
