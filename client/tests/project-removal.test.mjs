import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { createBoundedAttachmentFetch } from '../src/attachmentFetch.ts'
import { ApiError } from '../src/http.ts'
import { ProjectProblem } from '../src/projects.ts'
import {
    boundDownloadLimit,
    contentLengthOf,
    dispositionOf,
    downloadProjectFileInputOf,
    headerFileNameOf,
    mediaTypeOf,
    projectFileDownloadMaxBytes,
    projectFileIdOf,
    projectProblemMaxBytes,
    projectRulesMaxBytes,
    readFileRulesBytes,
    removeProjectFileInputOf,
    removeProjectInputOf,
    resolveSavedFileName,
    safeProjectFileName,
} from '../src/projectRemoval.ts'
import {
    createProjectRemovalHandlers,
    projectRemovalActions,
} from '../src/projectRemovalHandlers.ts'
import { createSession, memoryStore } from '../src/session.ts'
import { createAttachmentGateway } from '../src/sessionGateway.ts'

const ids = {
    project: '21212121-2121-4121-8121-212121212121',
    otherProject: '22222222-2222-4222-8222-222222222222',
    file: '33333333-3333-4333-8333-333333333333',
    otherFile: '44444444-4444-4444-8444-444444444444',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    zero: '00000000-0000-0000-0000-000000000000',
}

function ownerSession(role = 'owner') {
    return {
        userId: 'user-owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Alpha', slug: 'alpha', kind: 'team', role },
            { id: ids.otherSpace, name: 'Beta', slug: 'beta', kind: 'team', role: 'admin' },
        ],
    }
}

function problem(status, title, refusal) {
    const body = refusal ? { title, refusal } : { title }
    return Response.json(body, { status, headers: { 'content-type': 'application/problem+json' } })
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

function send(res, status, value, { type = 'application/json', headers = {} } = {}) {
    res.writeHead(status, { 'content-type': type, ...headers })
    res.end(
        typeof value === 'string' || Buffer.isBuffer(value) || value instanceof Uint8Array
            ? value
            : JSON.stringify(value),
    )
}

function signedInSession(fetchImpl) {
    const session = createSession({
        mode: 'browser',
        readAntiforgery: () => 'xsrf-token',
        fetch: fetchImpl,
    })
    return session
}

async function signedInTransport(fetchImpl, extras = {}) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'xsrf-token',
        fetch: fetchImpl,
        ...extras,
    })
    await request('login', {
        address: 'https://example.com',
        email: 'owner@example.com',
        password: 'correct-horse-battery',
    })
    return request
}

test('project removal actions are registered on implementedActions without duplicates', () => {
    assert.deepEqual([...projectRemovalActions], [
        'downloadProjectFile',
        'removeProjectFile',
        'removeProject',
    ])
    for (const action of projectRemovalActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }
    assert.equal(new Set(implementedActions).size, implementedActions.length)
})

test('pure validators enforce UUIDs, explicit boolean confirmation, bounds, and safe filenames', () => {
    assert.equal(projectFileIdOf({ file: ids.file }), ids.file)
    assert.throws(() => projectFileIdOf({}), ProjectProblem)
    assert.throws(() => projectFileIdOf({ file: 'not-a-uuid' }), ProjectProblem)
    assert.throws(() => projectFileIdOf({ file: ids.zero }), ProjectProblem)

    const downloadInput = downloadProjectFileInputOf({
        project: ids.project,
        file: ids.file,
        name: ' notes.txt ',
    })
    assert.equal(downloadInput.projectId, ids.project)
    assert.equal(downloadInput.fileId, ids.file)
    assert.equal(downloadInput.fallbackName, 'notes.txt')
    assert.equal(downloadInput.signal, undefined)

    const unsafeFallback = downloadProjectFileInputOf({
        project: ids.project,
        file: ids.file,
        name: '../secret.txt',
    })
    assert.equal(unsafeFallback.fallbackName, null)
    assert.throws(
        () => downloadProjectFileInputOf({ project: ids.project, file: ids.file, name: 42 }),
        ProjectProblem,
    )
    assert.throws(
        () => downloadProjectFileInputOf({ project: ids.project, file: ids.file, signal: 'bad' }),
        ProjectProblem,
    )

    // Explicit confirmation must be strict boolean true for both destructive actions.
    for (const bad of [undefined, null, false, 'true', 1, {}]) {
        assert.throws(
            () => removeProjectFileInputOf({ project: ids.project, file: ids.file, confirmed: bad }),
            ProjectProblem,
        )
        assert.throws(
            () => removeProjectInputOf({ project: ids.project, confirmed: bad }),
            ProjectProblem,
        )
    }
    assert.equal(
        removeProjectFileInputOf({ project: ids.project, file: ids.file, confirmed: true }).fileId,
        ids.file,
    )
    assert.equal(
        removeProjectInputOf({ project: ids.project, confirmed: true }).projectId,
        ids.project,
    )

    // Filename parsing and sanitization protect all host save adapters.
    assert.equal(safeProjectFileName('report (final).pdf'), 'report (final).pdf')
    assert.equal(safeProjectFileName('résumé.pdf'), 'résumé.pdf')
    assert.equal(safeProjectFileName('../etc/passwd'), null)
    assert.equal(safeProjectFileName('dir/file.txt'), null)
    assert.equal(safeProjectFileName('dir\\file.txt'), null)
    assert.equal(safeProjectFileName('a..b.txt'), null)
    assert.equal(safeProjectFileName('bad\r\nname.txt'), null)
    assert.equal(safeProjectFileName('bad\0name.txt'), null)
    assert.equal(safeProjectFileName('.'), null)
    assert.equal(safeProjectFileName('..'), null)
    assert.equal(safeProjectFileName('a'.repeat(201)), null)

    assert.equal(
        headerFileNameOf("attachment; filename*=UTF-8''r%C3%A9sum%C3%A9%202026.pdf"),
        'résumé 2026.pdf',
    )
    assert.equal(headerFileNameOf('attachment; filename="notes.txt"'), 'notes.txt')
    assert.equal(headerFileNameOf('attachment; filename=plain.txt'), 'plain.txt')
    assert.equal(headerFileNameOf("attachment; filename*=UTF-8''..%2Fevil.txt"), null)
    assert.equal(headerFileNameOf("attachment; filename*=UTF-8''%E0%A4%A"), null)
    assert.equal(
        resolveSavedFileName("attachment; filename*=UTF-8''..%2Fevil.txt", 'safe.txt'),
        'safe.txt',
    )
    assert.equal(resolveSavedFileName(null, '../evil.txt'), 'download')

    // Bounds and headers.
    assert.equal(boundDownloadLimit(1024), 1024)
    assert.equal(boundDownloadLimit(projectFileDownloadMaxBytes + 999), projectFileDownloadMaxBytes)
    assert.throws(() => boundDownloadLimit(0), ProjectProblem)
    assert.throws(() => boundDownloadLimit(-1), ProjectProblem)

    const enc = new TextEncoder()
    assert.equal(readFileRulesBytes(enc.encode(JSON.stringify({ maxFileBytes: 4096 }))), 4096)
    assert.equal(
        readFileRulesBytes(enc.encode(JSON.stringify({ maxFileBytes: 999_999_999 }))),
        projectFileDownloadMaxBytes,
    )
    assert.throws(() => readFileRulesBytes(enc.encode('not-json')), ProjectProblem)
    assert.throws(() => readFileRulesBytes(enc.encode('{"maxFileBytes":0}')), ProjectProblem)
    assert.throws(() => readFileRulesBytes(new Uint8Array([0xff, 0xfe])), ProjectProblem)

    assert.equal(contentLengthOf('0'), 0)
    assert.equal(contentLengthOf(' 128 '), 128)
    assert.equal(contentLengthOf('999999999999999999999999'), Number.POSITIVE_INFINITY)
    assert.equal(contentLengthOf('-5'), null)
    assert.equal(contentLengthOf('abc'), null)
    assert.equal(mediaTypeOf('text/plain; charset=utf-8'), 'text/plain')
    assert.equal(mediaTypeOf(null), 'application/octet-stream')
    assert.equal(dispositionOf("attachment; filename*=UTF-8''a.txt"), 'attachment')
    assert.equal(dispositionOf('inline'), 'inline')
})

test('downloadProjectFile saves bytes through host save in device mode for a member and returns a receipt', async () => {
    const password = 'correct-horse-battery'
    const user = ownerSession('member')
    const seen = []
    const saved = []
    const payload = new Uint8Array([72, 101, 108, 108, 111, 32, 112, 114, 111, 106, 101, 99, 116])
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        seen.push({ method: req.method, path: url.pathname + url.search, headers: req.headers })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, user)
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-member', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (req.headers.authorization !== 'Bearer access-member') {
            send(res, 401, { title: 'Sign in again.' }, { type: 'application/problem+json' })
            return
        }
        if (url.pathname === `/api/spaces/${ids.space}/files/rules`) {
            send(res, 200, { maxFileBytes: 4096 })
            return
        }
        if (
            url.pathname === `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}` &&
            url.searchParams.get('download') === 'true'
        ) {
            send(res, 200, payload, {
                type: 'text/plain; charset=utf-8',
                headers: {
                    'content-disposition': "attachment; filename*=UTF-8''project%20notes.txt",
                    'content-length': String(payload.byteLength),
                    'x-content-type-options': 'nosniff',
                },
            })
            return
        }
        if (
            url.pathname === `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.otherFile}` &&
            url.searchParams.get('download') === 'true'
        ) {
            send(res, 200, new Uint8Array(0), {
                type: 'application/octet-stream',
                headers: {
                    'content-disposition': "attachment; filename*=UTF-8''empty.bin",
                    'content-length': '0',
                },
            })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    try {
        const request = createApiTransport({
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
        await request('login', { address: server.origin, email: user.email, password })
        const receipt = await request('downloadProjectFile', {
            account: user.email,
            space: ids.space,
            project: ids.project,
            file: ids.file,
        })
        assert.deepEqual(receipt, {
            projectId: ids.project,
            fileId: ids.file,
            name: 'project notes.txt',
            contentType: 'text/plain',
            size: payload.byteLength,
            receipt: 'Saved project notes.txt.',
        })
        assert.equal('bytes' in receipt, false)
        assert.equal(saved.length, 1)
        assert.equal(saved[0].name, 'project notes.txt')
        assert.equal(saved[0].contentType, 'text/plain')
        assert.deepEqual([...saved[0].bytes], [...payload])

        // Zero-byte file downloads and saves cleanly.
        const emptyReceipt = await request('downloadProjectFile', {
            account: user.email,
            space: ids.space,
            project: ids.project,
            file: ids.otherFile,
        })
        assert.equal(emptyReceipt.size, 0)
        assert.equal(emptyReceipt.name, 'empty.bin')
        assert.equal(saved[1].bytes.byteLength, 0)

        const downloadCall = seen.find(
            (entry) => entry.method === 'GET' && entry.path.includes(`/files/${ids.file}`),
        )
        assert.equal(
            downloadCall.path,
            `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}?download=true`,
        )
        assert.equal(downloadCall.headers['x-xsrf-token'], undefined)
        assert.ok(seen.every((entry) => !entry.path.includes(ids.otherSpace)))
    } finally {
        await server.close()
    }
})

test('downloadProjectFile bounds declared Content-Length, chunked streams, server cap, rules JSON, and unsafe HTML', async () => {
    const saved = []
    let mode = 'declared-oversize'
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, ownerSession())
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === `/api/spaces/${ids.space}/files/rules`) {
            if (mode === 'huge-server-cap') {
                send(res, 200, { maxFileBytes: projectFileDownloadMaxBytes * 10 })
                return
            }
            if (mode === 'oversize-rules') {
                send(res, 200, ' '.repeat(projectRulesMaxBytes + 64), { type: 'application/json' })
                return
            }
            if (mode === 'non-json-rules') {
                send(res, 200, '{"maxFileBytes":1024}', { type: 'text/plain' })
                return
            }
            send(res, 200, { maxFileBytes: 16 })
            return
        }
        if (url.pathname === `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}`) {
            if (mode === 'declared-oversize') {
                res.writeHead(200, {
                    'content-type': 'application/octet-stream',
                    'content-disposition': "attachment; filename*=UTF-8''big.bin",
                    'content-length': '32',
                })
                res.end(Buffer.alloc(32, 1))
                return
            }
            if (mode === 'chunked-oversize') {
                res.writeHead(200, {
                    'content-type': 'application/octet-stream',
                    'content-disposition': "attachment; filename*=UTF-8''stream.bin",
                })
                res.write(Buffer.alloc(10, 2))
                res.write(Buffer.alloc(10, 3))
                res.end()
                return
            }
            if (mode === 'huge-server-cap') {
                res.writeHead(200, {
                    'content-type': 'application/octet-stream',
                    'content-disposition': "attachment; filename*=UTF-8''giant.bin",
                    'content-length': String(projectFileDownloadMaxBytes + 1),
                })
                res.end()
                return
            }
            if (mode === 'inline-html') {
                send(res, 200, '<script>alert(1)</script>', {
                    type: 'text/html; charset=utf-8',
                    headers: { 'content-disposition': 'inline; filename="page.html"' },
                })
                return
            }
            if (mode === 'redirect') {
                res.writeHead(302, { location: 'https://evil.example/file' })
                res.end()
                return
            }
            if (mode === 'traversal-name') {
                send(res, 200, Buffer.from('ok'), {
                    type: 'text/plain',
                    headers: {
                        'content-disposition': "attachment; filename*=UTF-8''..%2F..%2Fevil.txt",
                    },
                })
                return
            }
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    try {
        const request = createApiTransport({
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
        await request('login', {
            address: server.origin,
            email: 'owner@example.com',
            password: 'correct-horse-battery',
        })
        const base = {
            account: 'owner@example.com',
            space: ids.space,
            project: ids.project,
            file: ids.file,
        }

        mode = 'declared-oversize'
        await assert.rejects(
            request('downloadProjectFile', base),
            (error) => error instanceof ApiError && error.status === 413 && error.refusal === 'too_large',
        )

        mode = 'chunked-oversize'
        await assert.rejects(
            request('downloadProjectFile', base),
            (error) => error instanceof ApiError && error.status === 413 && error.refusal === 'too_large',
        )

        mode = 'huge-server-cap'
        await assert.rejects(
            request('downloadProjectFile', base),
            (error) => error instanceof ApiError && error.status === 413 && error.refusal === 'too_large',
        )

        mode = 'oversize-rules'
        await assert.rejects(request('downloadProjectFile', base), ProjectProblem)

        mode = 'non-json-rules'
        await assert.rejects(request('downloadProjectFile', base), ProjectProblem)

        mode = 'inline-html'
        await assert.rejects(request('downloadProjectFile', base), ProjectProblem)

        mode = 'redirect'
        await assert.rejects(
            request('downloadProjectFile', base),
            (error) => error instanceof ApiError && error.status === 0 && /redirected/.test(error.message),
        )
        assert.equal(saved.length, 0)

        mode = 'traversal-name'
        const fallback = await request('downloadProjectFile', { ...base, name: 'clean.txt' })
        assert.equal(fallback.name, 'clean.txt')
        assert.equal(saved.length, 1)
        assert.equal(saved[0].name, 'clean.txt')
    } finally {
        await server.close()
    }
})

test('downloadProjectFile fails closed without host save before network and propagates host save failures', async () => {
    let fetchCalls = 0
    const noSave = await signedInTransport(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        fetchCalls += 1
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(
        noSave('downloadProjectFile', {
            account: 'owner@example.com',
            space: ids.space,
            project: ids.project,
            file: ids.file,
        }),
        (error) => error instanceof ProjectProblem && /cannot save project files/.test(error.message),
    )
    assert.equal(fetchCalls, 0)

    const failingSave = await signedInTransport(
        async (url) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json(ownerSession())
            if (path === `/api/spaces/${ids.space}/files/rules`) {
                return Response.json({ maxFileBytes: 1024 })
            }
            if (path === `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}`) {
                return new Response(new Uint8Array([1, 2, 3]), {
                    status: 200,
                    headers: {
                        'content-type': 'application/octet-stream',
                        'content-disposition': "attachment; filename*=UTF-8''a.bin",
                    },
                })
            }
            throw new Error(`unexpected ${path}`)
        },
        {
            files: {
                async pick() {
                    return null
                },
                async save() {
                    throw new Error('Disk is full.')
                },
            },
        },
    )
    await assert.rejects(
        failingSave('downloadProjectFile', {
            account: 'owner@example.com',
            space: ids.space,
            project: ids.project,
            file: ids.file,
        }),
        /Disk is full/,
    )
})

test('removeProjectFile and removeProject require explicit confirmation before touching the network', async () => {
    let deleteCalls = 0
    const request = await signedInTransport(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        deleteCalls += 1
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const scope = { account: 'owner@example.com', space: ids.space, project: ids.project }
    for (const bad of [undefined, false, 'true', 1, null]) {
        await assert.rejects(
            request('removeProjectFile', { ...scope, file: ids.file, confirmed: bad }),
            ProjectProblem,
        )
        await assert.rejects(
            request('removeProject', { ...scope, confirmed: bad }),
            ProjectProblem,
        )
    }
    assert.equal(deleteCalls, 0)
})

test('removeProjectFile and removeProject execute single DELETE requests on v1 paths in browser and device modes', async () => {
    const seen = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        seen.push({ method: req.method, path: url.pathname + url.search, headers: req.headers })
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti-1; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, ownerSession())
            return
        }
        if (url.pathname === '/api/native/session') {
            send(res, 200, { accessToken: 'access-owner', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (
            req.method === 'DELETE' &&
            url.pathname === `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}`
        ) {
            res.writeHead(204)
            res.end()
            return
        }
        if (
            req.method === 'DELETE' &&
            url.pathname === `/api/spaces/${ids.space}/projects/${ids.project}`
        ) {
            res.writeHead(204)
            res.end()
            return
        }
        send(res, 404, { title: 'Not Found' }, { type: 'application/problem+json' })
    })
    try {
        // Browser mode: sends X-XSRF-TOKEN, no Authorization bearer.
        const browser = createApiTransport({
            mode: 'browser',
            readAntiforgery: () => 'anti-1',
        })
        await browser('login', {
            address: server.origin,
            email: 'owner@example.com',
            password: 'correct-horse-battery',
        })
        const removedFile = await browser('removeProjectFile', {
            account: 'owner@example.com',
            space: ids.space,
            project: ids.project,
            file: ids.file,
            confirmed: true,
        })
        assert.deepEqual(removedFile, {
            projectId: ids.project,
            fileId: ids.file,
            removed: true,
        })
        const browserDelete = seen.at(-1)
        assert.equal(browserDelete.method, 'DELETE')
        assert.equal(
            browserDelete.path,
            `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}`,
        )
        assert.equal(browserDelete.headers['x-xsrf-token'], 'anti-1')
        assert.equal(browserDelete.headers.authorization, undefined)

        // Device mode: sends Authorization Bearer, no X-XSRF-TOKEN.
        const device = createApiTransport({
            mode: 'device',
            store: memoryStore(),
        })
        await device('login', {
            address: server.origin,
            email: 'owner@example.com',
            password: 'correct-horse-battery',
        })
        const removedProject = await device('removeProject', {
            account: 'owner@example.com',
            space: ids.space,
            project: ids.project,
            confirmed: true,
        })
        assert.deepEqual(removedProject, {
            projectId: ids.project,
            removed: true,
        })
        const deviceDelete = seen.at(-1)
        assert.equal(deviceDelete.method, 'DELETE')
        assert.equal(deviceDelete.path, `/api/spaces/${ids.space}/projects/${ids.project}`)
        assert.equal(deviceDelete.headers.authorization, 'Bearer access-owner')
        assert.equal(deviceDelete.headers['x-xsrf-token'], undefined)
    } finally {
        await server.close()
    }
})

test('destructive removals never retry on any status, network drop, timeout, or redirect, and map refusals cleanly', async () => {
    const cases = [
        {
            name: '401 unauthorized',
            respond: () => problem(401, 'Unauthorized'),
            check: (err) => err instanceof ApiError && err.status === 401 && /Sign in/.test(err.message),
        },
        {
            name: '403 member forbidden',
            respond: () => problem(403, 'Forbidden'),
            check: (err) => err instanceof ApiError && err.status === 403 && /Only owners and admins/.test(err.message),
        },
        {
            name: '404 missing',
            respond: () => problem(404, 'Not Found'),
            check: (err) => err instanceof ApiError && err.status === 404 && /not available/.test(err.message),
        },
        {
            name: '409 conflict',
            respond: () => problem(409, 'Conflict'),
            check: (err) => err instanceof ApiError && err.status === 409 && /changed/.test(err.message),
        },
        {
            name: '429 rate limited',
            respond: () => problem(429, 'Too many requests.'),
            check: (err) => err instanceof ApiError && err.status === 429 && err.message === 'Too many requests.',
        },
        {
            name: '500 storage cleanup failure',
            respond: () => problem(500, 'Stored bytes could not be deleted.'),
            check: (err) =>
                err instanceof ApiError &&
                err.status === 500 &&
                err.message === 'Stored bytes could not be deleted.',
        },
        {
            name: '503 unavailable',
            respond: () => new Response('unavailable', { status: 503, headers: { 'content-type': 'text/plain' } }),
            check: (err) => err instanceof ApiError && err.status === 503,
        },
        {
            name: 'oversized problem body bounded',
            respond: () =>
                new Response(JSON.stringify({ title: 'x'.repeat(projectProblemMaxBytes + 1024) }), {
                    status: 500,
                    headers: { 'content-type': 'application/problem+json' },
                }),
            check: (err) => err instanceof ApiError && err.status === 500 && /refused the request/.test(err.message),
        },
        {
            name: 'unexpected 200 on DELETE fails closed',
            respond: () => Response.json({ ok: true }, { status: 200 }),
            check: (err) => err instanceof ProjectProblem,
        },
        {
            name: '302 redirect refused',
            respond: () => new Response(null, { status: 302, headers: { location: 'https://evil.example' } }),
            check: (err) => err instanceof ApiError && err.status === 0 && /redirected/.test(err.message),
        },
        {
            name: 'network TypeError',
            respond: () => {
                throw new TypeError('fetch failed')
            },
            check: (err) => err instanceof ApiError && err.status === 0 && /Couldn’t connect/.test(err.message),
        },
    ]

    for (const action of ['removeProjectFile', 'removeProject']) {
        for (const item of cases) {
            let deleteAttempts = 0
            const request = await signedInTransport(async (url, init) => {
                const path = new URL(url).pathname
                if (path === '/api/antiforgery') return Response.json({})
                if (path === '/api/sign-in') return Response.json(ownerSession())
                if (init.method === 'DELETE') {
                    deleteAttempts += 1
                    return item.respond()
                }
                throw new Error(`unexpected ${init.method} ${path}`)
            })
            const args =
                action === 'removeProjectFile'
                    ? {
                          account: 'owner@example.com',
                          space: ids.space,
                          project: ids.project,
                          file: ids.file,
                          confirmed: true,
                      }
                    : {
                          account: 'owner@example.com',
                          space: ids.space,
                          project: ids.project,
                          confirmed: true,
                      }
            await assert.rejects(
                request(action, args),
                (err) => {
                    assert.equal(item.check(err), true, `${action} / ${item.name}: got ${err}`)
                    return true
                },
            )
            assert.equal(deleteAttempts, 1, `${action} must never retry on ${item.name}`)
        }
    }
})

test('spaceBound blocks cross-space project removal and download without switching the active space', async () => {
    let networkCalls = 0
    const saved = []
    const request = await signedInTransport(
        async (url, init) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json(ownerSession())
            if (path === `/api/spaces/${ids.space}/projects` && init.method === 'GET') {
                return Response.json([])
            }
            networkCalls += 1
            throw new Error(`unexpected ${init.method} ${path}`)
        },
        {
            files: {
                async pick() {
                    return null
                },
                async save(file) {
                    saved.push(file)
                },
            },
        },
    )
    // Choose ids.space as the active space.
    await request('projects', { account: 'owner@example.com', space: ids.space })
    assert.equal(networkCalls, 0)

    // Stale requests targeting ids.otherSpace must be refused without switching space or hitting network.
    await assert.rejects(
        request('downloadProjectFile', {
            account: 'owner@example.com',
            space: ids.otherSpace,
            project: ids.project,
            file: ids.file,
        }),
        /another space/,
    )
    await assert.rejects(
        request('removeProjectFile', {
            account: 'owner@example.com',
            space: ids.otherSpace,
            project: ids.project,
            file: ids.file,
            confirmed: true,
        }),
        /another space/,
    )
    await assert.rejects(
        request('removeProject', {
            account: 'owner@example.com',
            space: ids.otherSpace,
            project: ids.project,
            confirmed: true,
        }),
        /another space/,
    )
    // Cross-account request is also refused without touching network.
    await assert.rejects(
        request('removeProject', {
            account: 'other@example.com',
            space: ids.space,
            project: ids.project,
            confirmed: true,
        }),
        /another account/,
    )
    assert.equal(networkCalls, 0)
    assert.equal(saved.length, 0)
})

test('session reset mid-flight aborts in-flight download and delete and never invokes host save', async () => {
    const session = signedInSession(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === '/api/sign-out') return new Response(null, { status: 204 })
        throw new Error(`unexpected ${path}`)
    })
    session.bind('https://example.com')
    await session.signIn('owner@example.com', 'correct-horse-battery')
    session.useSpace('owner@example.com', ids.space)

    let abortedSignals = 0
    let savedCalls = 0
    let releaseDownload
    let releaseDelete
    let downloadStarted
    let deleteStarted
    const downloadReady = new Promise((resolve) => {
        downloadStarted = resolve
    })
    const deleteReady = new Promise((resolve) => {
        deleteStarted = resolve
    })
    const gateway = createAttachmentGateway(session, {
        fetch: createBoundedAttachmentFetch(async (url, init) => {
            const path = new URL(url).pathname
            if (path === `/api/spaces/${ids.space}/files/rules`) {
                return Response.json({ maxFileBytes: 1024 })
            }
            if (init.method === 'GET' && path.includes(`/files/${ids.file}`)) {
                init.signal.addEventListener('abort', () => {
                    abortedSignals += 1
                })
                downloadStarted()
                await new Promise((resolve) => {
                    releaseDownload = resolve
                })
                return new Response(new Uint8Array([1, 2, 3]), {
                    status: 200,
                    headers: {
                        'content-type': 'application/octet-stream',
                        'content-disposition': "attachment; filename*=UTF-8''a.bin",
                    },
                })
            }
            if (init.method === 'DELETE' && path === `/api/spaces/${ids.space}/projects/${ids.project}`) {
                init.signal.addEventListener('abort', () => {
                    abortedSignals += 1
                })
                deleteStarted()
                await new Promise((resolve) => {
                    releaseDelete = resolve
                })
                return new Response(null, { status: 204 })
            }
            throw new Error(`unexpected ${init.method} ${path}`)
        }),
    })
    const handlers = createProjectRemovalHandlers(gateway, {
        async pick() {
            return null
        },
        async save() {
            savedCalls += 1
        },
    })

    const pendingDownload = handlers.handle('downloadProjectFile', {
        project: ids.project,
        file: ids.file,
    })
    const pendingDelete = handlers.handle('removeProject', {
        project: ids.project,
        confirmed: true,
    })
    await Promise.all([downloadReady, deleteReady])
    // Switch space while both requests are in flight.
    session.useSpace('owner@example.com', ids.otherSpace)
    releaseDownload()
    releaseDelete()

    await assert.rejects(pendingDownload, /session changed/)
    await assert.rejects(pendingDelete, /session changed/)
    assert.equal(abortedSignals, 2)
    assert.equal(savedCalls, 0)
    handlers.dispose()
})

test('caller AbortSignal cancels pre-aborted and in-flight downloads and removals without retrying or saving', async () => {
    const session = signedInSession(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        throw new Error(`unexpected ${path}`)
    })
    session.bind('https://example.com')
    await session.signIn('owner@example.com', 'correct-horse-battery')
    session.useSpace('owner@example.com', ids.space)

    let fetchCount = 0
    let deleteCount = 0
    let saveCount = 0
    let streamCancelled = false
    let releaseRead
    let readStarted
    const readReady = new Promise((resolve) => {
        readStarted = resolve
    })
    let releaseDelete
    let deleteStarted
    const deleteReady = new Promise((resolve) => {
        deleteStarted = resolve
    })

    const gateway = createAttachmentGateway(session, {
        fetch: createBoundedAttachmentFetch(async (url, init) => {
            fetchCount += 1
            const path = new URL(url).pathname
            if (path === `/api/spaces/${ids.space}/files/rules`) {
                return Response.json({ maxFileBytes: 1024 })
            }
            if (init.method === 'GET' && path.includes(`/files/${ids.file}`)) {
                return {
                    ok: true,
                    status: 200,
                    type: 'basic',
                    headers: new Headers({
                        'content-type': 'application/octet-stream',
                        'content-disposition': "attachment; filename*=UTF-8''slow.bin",
                    }),
                    text: async () => '',
                    body: {
                        getReader() {
                            return {
                                async read() {
                                    readStarted()
                                    await new Promise((resolve) => {
                                        releaseRead = resolve
                                    })
                                    return { done: true, value: undefined }
                                },
                                async cancel() {
                                    streamCancelled = true
                                },
                            }
                        },
                    },
                }
            }
            if (init.method === 'DELETE') {
                deleteCount += 1
                deleteStarted()
                await new Promise((resolve) => {
                    releaseDelete = resolve
                })
                return new Response(null, { status: 204 })
            }
            throw new Error(`unexpected ${init.method} ${path}`)
        }),
    })
    const handlers = createProjectRemovalHandlers(gateway, {
        async pick() {
            return null
        },
        async save() {
            saveCount += 1
        },
    })

    // Pre-aborted signals make zero network calls.
    const preAborted = new AbortController()
    preAborted.abort()
    await assert.rejects(
        handlers.handle('downloadProjectFile', {
            project: ids.project,
            file: ids.file,
            signal: preAborted.signal,
        }),
        (err) => err instanceof Error && err.name === 'AbortError' && /download was cancelled/.test(err.message),
    )
    await assert.rejects(
        handlers.handle('removeProjectFile', {
            project: ids.project,
            file: ids.file,
            confirmed: true,
            signal: preAborted.signal,
        }),
        (err) => err instanceof Error && err.name === 'AbortError' && /project file was cancelled/.test(err.message),
    )
    await assert.rejects(
        handlers.handle('removeProject', {
            project: ids.project,
            confirmed: true,
            signal: preAborted.signal,
        }),
        (err) => err instanceof Error && err.name === 'AbortError' && /project was cancelled/.test(err.message),
    )
    assert.equal(fetchCount, 0)

    // Mid-flight download stream abort cancels the body reader and never calls host save.
    const downloadAbort = new AbortController()
    const pendingDownload = handlers.handle('downloadProjectFile', {
        project: ids.project,
        file: ids.file,
        signal: downloadAbort.signal,
    })
    await readReady
    downloadAbort.abort()
    releaseRead()
    await assert.rejects(
        pendingDownload,
        (err) => err instanceof Error && err.name === 'AbortError' && /cancelled/.test(err.message),
    )
    assert.equal(streamCancelled, true)
    assert.equal(saveCount, 0)

    // Mid-flight DELETE abort cancels and never retries.
    const deleteAbort = new AbortController()
    const pendingDelete = handlers.handle('removeProjectFile', {
        project: ids.project,
        file: ids.file,
        confirmed: true,
        signal: deleteAbort.signal,
    })
    await deleteReady
    deleteAbort.abort()
    releaseDelete()
    await assert.rejects(
        pendingDelete,
        (err) => err instanceof Error && err.name === 'AbortError' && /cancelled/.test(err.message),
    )
    assert.equal(deleteCount, 1)

    handlers.dispose()
})

test('cancellation during authorize prevents fetch, and session reset during host save rejects stale completion', async () => {
    let authStarted
    const authReady = new Promise((resolve) => {
        authStarted = resolve
    })
    let fetchCalls = 0
    const scope = {
        origin: 'https://example.com',
        userId: 'user-owner',
        email: 'owner@example.com',
        spaceId: ids.space,
        generation: 1,
    }
    const authGateway = {
        scope: () => scope,
        onReset: () => () => {},
        authorize: () =>
            new Promise(() => {
                authStarted()
            }),
        fetch: async () => {
            fetchCalls += 1
            throw new Error('should not fetch')
        },
    }
    const authHandlers = createProjectRemovalHandlers(authGateway, {
        async pick() {
            return null
        },
        async save() {},
    })
    const authAbort = new AbortController()
    const pendingAuth = authHandlers.handle('removeProject', {
        project: ids.project,
        confirmed: true,
        signal: authAbort.signal,
    })
    await authReady
    authAbort.abort()
    await assert.rejects(
        pendingAuth,
        (err) => err instanceof Error && err.name === 'AbortError' && /cancelled/.test(err.message),
    )
    assert.equal(fetchCalls, 0)
    authHandlers.dispose()

    // Session reset while host save is open rejects stale completion.
    const session = signedInSession(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        throw new Error(`unexpected ${path}`)
    })
    session.bind('https://example.com')
    await session.signIn('owner@example.com', 'correct-horse-battery')
    session.useSpace('owner@example.com', ids.space)
    let saveStarted
    let releaseSave
    const saveReady = new Promise((resolve) => {
        saveStarted = resolve
    })
    const saveGateway = createAttachmentGateway(session, {
        fetch: createBoundedAttachmentFetch(async (url) => {
            const path = new URL(url).pathname
            if (path === `/api/spaces/${ids.space}/files/rules`) {
                return Response.json({ maxFileBytes: 1024 })
            }
            if (path === `/api/spaces/${ids.space}/projects/${ids.project}/files/${ids.file}`) {
                return new Response(new Uint8Array([7, 8]), {
                    status: 200,
                    headers: {
                        'content-type': 'application/octet-stream',
                        'content-disposition': "attachment; filename*=UTF-8''saved.bin",
                    },
                })
            }
            throw new Error(`unexpected ${path}`)
        }),
    })
    const saveHandlers = createProjectRemovalHandlers(saveGateway, {
        async pick() {
            return null
        },
        async save() {
            saveStarted()
            await new Promise((resolve) => {
                releaseSave = resolve
            })
        },
    })
    const pendingSave = saveHandlers.handle('downloadProjectFile', {
        project: ids.project,
        file: ids.file,
    })
    await saveReady
    session.useSpace('owner@example.com', ids.otherSpace)
    releaseSave()
    await assert.rejects(pendingSave, /session changed/)
    saveHandlers.dispose()
})

test('HTTP timeout aborts stuck download/delete without retry, while interactive host save outlives HTTP timeout', async () => {
    const session = signedInSession(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        throw new Error(`unexpected ${path}`)
    })
    session.bind('https://example.com')
    await session.signIn('owner@example.com', 'correct-horse-battery')
    session.useSpace('owner@example.com', ids.space)

    let deleteCalls = 0
    let saveCalls = 0
    let hangDownload = true
    const gateway = createAttachmentGateway(session, {
        timeoutMs: 25,
        fetch: createBoundedAttachmentFetch(async (url, init) => {
            const path = new URL(url).pathname
            if (path === `/api/spaces/${ids.space}/files/rules`) {
                return Response.json({ maxFileBytes: 1024 })
            }
            if (init.method === 'GET' && path.includes(`/files/${ids.file}`)) {
                if (hangDownload) {
                    await new Promise((_, reject) => {
                        init.signal.addEventListener('abort', () => {
                            const err = new Error('aborted')
                            err.name = 'AbortError'
                            reject(err)
                        })
                    })
                }
                return new Response(new Uint8Array([4, 5, 6]), {
                    status: 200,
                    headers: {
                        'content-type': 'application/octet-stream',
                        'content-disposition': "attachment; filename*=UTF-8''ok.bin",
                    },
                })
            }
            if (init.method === 'DELETE') {
                deleteCalls += 1
                await new Promise((_, reject) => {
                    init.signal.addEventListener('abort', () => {
                        const err = new Error('aborted')
                        err.name = 'AbortError'
                        reject(err)
                    })
                })
            }
            throw new Error(`unexpected ${init.method} ${path}`)
        }),
    })
    const handlers = createProjectRemovalHandlers(gateway, {
        async pick() {
            return null
        },
        async save() {
            saveCalls += 1
            // Simulate a native OS save dialog open longer than timeoutMs.
            await new Promise((resolve) => setTimeout(resolve, 50))
        },
    })

    await assert.rejects(
        handlers.handle('downloadProjectFile', { project: ids.project, file: ids.file }),
        (err) => err instanceof ApiError && err.status === 0 && /ran out of time/.test(err.message),
    )
    assert.equal(saveCalls, 0)

    await assert.rejects(
        handlers.handle('removeProject', { project: ids.project, confirmed: true }),
        (err) => err instanceof ApiError && err.status === 0 && /ran out of time/.test(err.message),
    )
    assert.equal(deleteCalls, 1)

    // Once bytes finish downloading, interactive host save is not cut short by the HTTP timeout.
    hangDownload = false
    const receipt = await handlers.handle('downloadProjectFile', {
        project: ids.project,
        file: ids.file,
    })
    assert.equal(receipt.name, 'ok.bin')
    assert.equal(receipt.size, 3)
    assert.equal(saveCalls, 1)

    handlers.dispose()
})

test('dispose aborts active requests and rejects subsequent calls as cancelled', async () => {
    const session = signedInSession(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        throw new Error(`unexpected ${path}`)
    })
    session.bind('https://example.com')
    await session.signIn('owner@example.com', 'correct-horse-battery')
    session.useSpace('owner@example.com', ids.space)

    let started
    const ready = new Promise((resolve) => {
        started = resolve
    })
    const gateway = createAttachmentGateway(session, {
        fetch: createBoundedAttachmentFetch(async (_url, init) => {
            started()
            await new Promise((_, reject) => {
                init.signal.addEventListener('abort', () => {
                    const err = new Error('aborted')
                    err.name = 'AbortError'
                    reject(err)
                })
            })
            throw new Error('unreachable')
        }),
    })
    const handlers = createProjectRemovalHandlers(gateway, {
        async pick() {
            return null
        },
        async save() {},
    })

    const pending = handlers.handle('removeProject', { project: ids.project, confirmed: true })
    await ready
    handlers.dispose()
    await assert.rejects(pending, (err) => err instanceof Error && err.name === 'AbortError')
    await assert.rejects(
        handlers.handle('removeProject', { project: ids.project, confirmed: true }),
        (err) => err instanceof Error && err.name === 'AbortError',
    )
})
