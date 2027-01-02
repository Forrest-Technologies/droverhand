import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { ApiError } from '../src/http.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { createSession, memoryStore } from '../src/session.ts'
import {
    ProjectProblem,
    createBodyOf,
    editBodyOf,
    projectIdOf,
    readProject,
    readProjectFile,
    readProjectFiles,
    readProjectThreads,
    readProjects,
} from '../src/projects.ts'
import {
    createProjectFileHandlers,
    handleProjects,
    projectActions,
    projectJsonActions,
} from '../src/projectHandlers.ts'
import { readFileSync } from 'node:fs'
import { fileWorkPayload } from '../src/fileWorkPayload.ts'
import { createAttachmentGateway } from '../src/sessionGateway.ts'
import { createBoundedAttachmentFetch } from '../src/attachmentFetch.ts'

const ids = {
    project: '21212121-2121-4121-8121-212121212121',
    otherProject: '22222222-2222-4222-8222-222222222222',
    bot: '11111111-1111-4111-8111-111111111111',
    otherBot: '13131313-1313-4131-8131-131313131313',
    thread: '16161616-1616-4161-8161-161616161616',
    file: '33333333-3333-4333-8333-333333333333',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function project(overrides = {}) {
    return {
        id: ids.project,
        name: 'Desk',
        description: 'Work',
        instructions: 'Check drafts',
        botIds: [ids.bot, ids.otherBot],
        createdAt: '2026-12-18T12:00:00Z',
        updatedAt: '2026-12-18T12:00:00Z',
        ...overrides,
    }
}

function thread(overrides = {}) {
    return {
        id: ids.thread,
        botId: ids.bot,
        isMain: false,
        isShared: false,
        lastActivityAt: '2026-12-18T12:00:00Z',
        title: 'Notes',
        projectId: ids.project,
        ...overrides,
    }
}

function storedFile(overrides = {}) {
    return {
        id: ids.file,
        name: 'notes.txt',
        size: 12,
        contentType: 'text/plain',
        kind: 'text',
        ...overrides,
    }
}

function fileEntry(overrides = {}) {
    return {
        file: storedFile(),
        projectId: ids.project,
        uploadedAt: '2026-12-18T12:05:00Z',
        ...overrides,
    }
}

function ownerSession(role = 'owner') {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
        ],
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(fetchImpl, extras = {}) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: fetchImpl,
        ...extras,
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return request
}

function client(respond) {
    const calls = []
    return {
        calls,
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return respond({ method, path, body, calls })
        },
    }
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

function send(res, status, value, { type = 'application/json', headers = {} } = {}) {
    res.writeHead(status, { 'content-type': type, ...headers })
    res.end(typeof value === 'string' || Buffer.isBuffer(value) || value instanceof Uint8Array ? value : JSON.stringify(value))
}

test('project projections keep ProjectView shapes and assigned bots', () => {
    assert.equal(projectIdOf({ project: ids.project }), ids.project)
    assert.deepEqual(createBodyOf({ name: ' Desk ' }), {
        name: 'Desk',
        description: null,
        instructions: null,
        botIds: null,
    })
    assert.deepEqual(editBodyOf({ project: ids.project, instructions: '', botIds: [] }), {
        name: null,
        description: null,
        instructions: '',
        botIds: [],
    })
    const listed = readProjects([project({ botIds: null, description: undefined })])
    assert.deepEqual(listed[0], {
        id: ids.project,
        name: 'Desk',
        description: '',
        instructions: 'Check drafts',
    })
    assert.equal('createdAt' in listed[0], false)
    // Null takes the knowledge base away, and leaving it out keeps the one that is there.
    assert.equal(editBodyOf({ project: ids.project, knowledgeBaseId: null }).knowledgeBaseId, null)
    assert.equal(editBodyOf({ project: ids.project, knowledgeBaseId: ids.file }).knowledgeBaseId, ids.file)
    assert.equal('knowledgeBaseId' in editBodyOf({ project: ids.project, name: 'Desk' }), false)
    assert.throws(() => editBodyOf({ project: ids.project, knowledgeBaseId: '../bots' }), { message: 'Choose a knowledge base that is still in this space.' })
    assert.equal(readProject(project({ knowledgeBaseId: ids.file })).knowledgeBaseId, ids.file)
    assert.equal(readProject(project({ knowledgeBaseId: null })).knowledgeBaseId, null)
    assert.equal('knowledgeBaseId' in readProject(project()), false)
    const assigned = readProject(project())
    assert.deepEqual(assigned.botIds, [ids.bot, ids.otherBot])
    const threads = readProjectThreads([thread({ projectId: undefined })], ids.project)
    assert.equal(threads[0].projectId, ids.project)
    assert.equal(threads[0].title, 'Notes')
    const files = readProjectFiles([fileEntry({ file: storedFile({ size: '12', caption: 'Draft' }) })], ids.project)
    assert.deepEqual(files[0], {
        file: { id: ids.file, name: 'notes.txt', size: 12, contentType: 'text/plain', kind: 'text', caption: 'Draft' },
        uploadedAt: '2026-12-18T12:05:00Z',
    })
    assert.equal('projectId' in files[0], false)
})

test('handlers list, read, create, edit, and list files on v1 paths', async () => {
    const httpClient = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/projects` && method === 'GET') {
            return { status: 200, value: [project()] }
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}` && method === 'GET') {
            return { status: 200, value: project() }
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}/threads` && method === 'GET') {
            return { status: 200, value: [thread()] }
        }
        if (path === `/api/spaces/${ids.space}/projects` && method === 'POST') {
            assert.deepEqual(body, { name: 'Desk', description: null, instructions: null, botIds: null })
            return { status: 201, value: project({ botIds: null, description: '', instructions: '' }) }
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}` && method === 'PUT') {
            assert.deepEqual(body, {
                name: null,
                description: null,
                instructions: '',
                botIds: [ids.otherBot],
            })
            return { status: 200, value: project({ instructions: '', botIds: [ids.otherBot] }) }
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}/files` && method === 'GET') {
            return { status: 200, value: [fileEntry()] }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleProjects(httpClient, 'projects')
    assert.deepEqual(listed[0].botIds, [ids.bot, ids.otherBot])
    const current = await handleProjects(httpClient, 'getProject', { project: ids.project })
    assert.equal(current.name, 'Desk')
    const chats = await handleProjects(httpClient, 'project', { project: ids.project })
    assert.equal(chats[0].id, ids.thread)
    const created = await handleProjects(httpClient, 'createProject', { name: 'Desk' })
    assert.equal(created.botIds, undefined)
    const edited = await handleProjects(httpClient, 'editProject', {
        project: ids.project,
        instructions: '',
        botIds: [ids.otherBot],
    })
    assert.deepEqual(edited.botIds, [ids.otherBot])
    const files = await handleProjects(httpClient, 'projectFiles', { project: ids.project })
    assert.equal(files[0].file.id, ids.file)
    assert.deepEqual(
        httpClient.calls.map((call) => `${call.method} ${call.path}`),
        [
            `GET /api/spaces/${ids.space}/projects`,
            `GET /api/spaces/${ids.space}/projects/${ids.project}`,
            `GET /api/spaces/${ids.space}/projects/${ids.project}/threads`,
            `POST /api/spaces/${ids.space}/projects`,
            `PUT /api/spaces/${ids.space}/projects/${ids.project}`,
            `GET /api/spaces/${ids.space}/projects/${ids.project}/files`,
        ],
    )
})

test('the transport maps ProjectView and list actions through the chosen space', async () => {
    for (const action of projectActions) {
        assert.ok(implementedActions.includes(action))
    }
    assert.equal(implementedActions.includes('create'), true)
    assert.equal(implementedActions.includes('move'), true)
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/projects` && init.method === 'GET') {
            return Response.json([project()])
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}` && init.method === 'GET') {
            return Response.json(project())
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}/threads` && init.method === 'GET') {
            return Response.json([thread()])
        }
        if (path === `/api/spaces/${ids.space}/projects` && init.method === 'POST') {
            assert.equal(JSON.parse(init.body).name, 'Desk')
            return Response.json(project({ botIds: null }), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}` && init.method === 'PUT') {
            const body = JSON.parse(init.body)
            assert.equal(body.name, null)
            assert.deepEqual(body.botIds, [])
            return Response.json(project({ botIds: null }))
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}/files` && init.method === 'GET') {
            return Response.json([fileEntry()])
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/threads` && init.method === 'POST') {
            assert.deepEqual(JSON.parse(init.body), { title: 'Notes', projectId: ids.project })
            return Response.json(thread(), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/project` && init.method === 'PUT') {
            assert.deepEqual(JSON.parse(init.body), { projectId: ids.otherProject })
            return Response.json(thread({ projectId: ids.otherProject }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('projects', scope)
    assert.equal(listed[0].name, 'Desk')
    const current = await request('getProject', { ...scope, project: ids.project })
    assert.deepEqual(current.botIds, [ids.bot, ids.otherBot])
    const chats = await request('project', { ...scope, project: ids.project })
    assert.equal(chats[0].botId, ids.bot)
    const created = await request('createProject', { ...scope, name: 'Desk' })
    assert.equal(created.id, ids.project)
    const edited = await request('editProject', { ...scope, project: ids.project, botIds: [] })
    assert.equal(edited.botIds, undefined)
    const files = await request('projectFiles', { ...scope, project: ids.project })
    assert.equal(files[0].uploadedAt, '2026-12-18T12:05:00Z')
    const chat = await request('create', { ...scope, project: ids.project, bot: ids.bot, name: 'Notes' })
    assert.equal(chat.projectId, ids.project)
    const moved = await request('move', { ...scope, thread: chat.id, project: ids.otherProject })
    assert.equal(moved.projectId, ids.otherProject)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('tenant switching keeps projects inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}`) {
            await held
            return Response.json(project())
        }
        if (path === `/api/spaces/${ids.otherSpace}/projects/${ids.project}`) {
            return Response.json(project({ name: 'Other space project', botIds: [ids.otherBot] }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('getProject', { ...scope, space: 'outside', project: ids.project }), /another space/)
    await assert.rejects(request('getProject', { ...scope, project: 'not-a-project' }), /project of this space/)
    const pending = request('getProject', { ...scope, project: ids.project })
    const switched = request('getProject', { ...other, project: ids.project })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.name, 'Other space project')
    assert.deepEqual(listed.botIds, [ids.otherBot])
})

test('member writes, missing projects, and refused bots stay refusals', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, project: ids.project }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/projects` && init.method === 'GET') {
            return Response.json([project()])
        }
        if (path === `/api/spaces/${ids.space}/projects` && init.method === 'POST') {
            return problem(403, 'Only owners and admins can change projects.')
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}` && init.method === 'PUT') {
            return problem(400, 'Choose bots that are still in this space.')
        }
        if (path === `/api/spaces/${ids.space}/projects/${ids.project}` && init.method === 'GET') {
            return problem(404, 'Not Found')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('projects', scope)
    assert.equal(listed.length, 1)
    await assert.rejects(request('createProject', { ...scope, name: 'Desk' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        return true
    })
    await assert.rejects(request('editProject', { ...scope, botIds: [ids.otherBot] }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        assert.match(error.message, /still in this space/)
        return true
    })
    await assert.rejects(request('getProject', scope), (error) => error instanceof ApiError && error.status === 404)
})

test('unreadable project answers fail closed and unknown actions stay unmapped', async () => {
    const httpClient = client(async ({ path }) => {
        if (path.endsWith('/projects')) return { status: 200, value: [{ id: ids.project, name: 'Desk' }] }
        if (path.endsWith('/threads')) return { status: 200, value: [thread({ projectId: ids.otherProject })] }
        if (path.endsWith('/files')) return { status: 200, value: [fileEntry({ projectId: ids.otherProject })] }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleProjects(httpClient, 'projects'), ProjectProblem)
    await assert.rejects(handleProjects(httpClient, 'project', { project: ids.project }), ProjectProblem)
    await assert.rejects(handleProjects(httpClient, 'projectFiles', { project: ids.project }), ProjectProblem)
    await assert.rejects(handleProjects(httpClient, 'createProject', {}), /name of up to 200/)
    await assert.rejects(handleProjects(httpClient, 'editProject', { project: ids.project, botIds: ['nope'] }), /still in this space/)
    await assert.rejects(handleProjects(httpClient, 'move', { project: ids.project }), /no HTTP mapping/)
    await assert.rejects(handleProjects(httpClient, 'create', { project: ids.project }), /no HTTP mapping/)
    assert.throws(() => readProject(project({ id: 'nope' })), ProjectProblem)
    assert.throws(() => readProjectFile(fileEntry({ uploadedAt: '' }), ids.project), ProjectProblem)
    for (const action of projectJsonActions) assert.ok(projectActions.includes(action))
})

test('uploadProjectFile uses a scoped picker and the bounded project file port', async () => {
    const password = 'correct-horse-battery'
    const user = {
        userId: 'user-1',
        email: 'ada@example.com',
        displayName: 'Ada',
        spaces: [
            { id: ids.space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
            { id: ids.otherSpace, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
        ],
    }
    const seen = []
    const picks = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        const record = { method: req.method, path: url.pathname + url.search, headers: req.headers }
        if (url.pathname === '/api/antiforgery') {
            seen.push(record)
            send(res, 204, '', { headers: { 'set-cookie': 'XSRF-TOKEN=anti; Path=/' } })
            return
        }
        if (url.pathname === '/api/sign-in') {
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
        if (url.pathname === `/api/spaces/${ids.space}/files/rules`) {
            seen.push(record)
            send(res, 200, { maxFileBytes: 1024 })
            return
        }
        if (url.pathname === `/api/spaces/${ids.space}/projects/${ids.project}/files` && req.method === 'POST') {
            record.body = await raw(req)
            seen.push(record)
            send(res, 201, fileEntry({ file: storedFile({ size: record.body.byteLength, name: url.searchParams.get('name') }) }))
            return
        }
        seen.push(record)
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    try {
        const request = createApiTransport({
            mode: 'device',
            store: memoryStore(),
            files: {
                async pick(options) {
                    picks.push(options)
                    if (options.purpose !== 'project' && options.purpose !== 'attachment' && options.purpose !== 'portrait') {
                        throw new Error('unexpected purpose')
                    }
                    return bytesHandle({
                        localId: 'pick-project',
                        name: 'notes.txt',
                        bytes: new Uint8Array([1, 2, 3, 4]),
                        contentType: 'text/plain',
                    })
                },
            },
        })
        await request('login', { address: server.origin, email: user.email, password })
        const uploaded = await request('uploadProjectFile', {
            account: user.email,
            space: ids.space,
            project: ids.project,
        })
        assert.equal(uploaded.file.name, 'notes.txt')
        assert.equal(uploaded.file.size, 4)
        assert.equal(uploaded.uploadedAt, '2026-12-18T12:05:00Z')
        assert.equal(picks[0].purpose, 'project')
        const upload = seen.find((entry) => entry.method === 'POST' && entry.path.includes('/projects/'))
        assert.equal(upload.path, `/api/spaces/${ids.space}/projects/${ids.project}/files?name=notes.txt`)
        assert.equal(upload.headers['content-type'], 'application/octet-stream')
        assert.deepEqual([...upload.body], [1, 2, 3, 4])
        assert.ok(seen.every((entry) => !String(entry.path).includes(ids.otherSpace)))

        const cancelled = createApiTransport({
            mode: 'device',
            store: memoryStore(),
            files: { pick: async () => null },
        })
        await cancelled('login', { address: server.origin, email: user.email, password })
        assert.equal(await cancelled('uploadProjectFile', { account: user.email, space: ids.space, project: ids.project }), null)

        const oversized = createApiTransport({
            mode: 'device',
            store: memoryStore(),
            files: {
                pick: async () =>
                    bytesHandle({
                        localId: 'big',
                        name: 'big.bin',
                        bytes: new Uint8Array(2048),
                        size: 2048,
                    }),
            },
        })
        await oversized('login', { address: server.origin, email: user.email, password })
        await assert.rejects(
            oversized('uploadProjectFile', { account: user.email, space: ids.space, project: ids.project }),
            /larger than the most this server takes/,
        )
    } finally {
        await server.close()
    }
})

test('a project file upload stays bound to the space that picked it', async () => {
    const session = createSession({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: async (url) => {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') return Response.json(ownerSession())
            throw new Error(`unexpected ${path}`)
        },
    })
    session.bind('https://example.com')
    await session.signIn('owner@example.com', 'secret-password')
    session.useSpace('owner@example.com', ids.space)
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const gateway = createAttachmentGateway(session, {
        fetch: createBoundedAttachmentFetch(async (url) => {
            const path = new URL(url).pathname
            if (path === `/api/spaces/${ids.space}/files/rules`) {
                await held
                return {
                    ok: true,
                    status: 200,
                    type: 'basic',
                    headers: { get: () => 'application/json' },
                    text: async () => JSON.stringify({ maxFileBytes: 1024 }),
                    arrayBuffer: async () => new ArrayBuffer(0),
                }
            }
            throw new Error(`unexpected ${path}`)
        }),
    })
    const handlers = createProjectFileHandlers(
        gateway,
        {
            pick: async () =>
                bytesHandle({
                    localId: 'held',
                    name: 'notes.txt',
                    bytes: new Uint8Array([9]),
                    contentType: 'text/plain',
                }),
        },
    )
    const pending = handlers.upload({ project: ids.project })
    session.useSpace('owner@example.com', ids.otherSpace)
    release()
    await assert.rejects(pending, /server changed|session changed|no longer available/)
})

test('board operations stay in the selected project and never take another route from a card number', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return { status: 200, value: { cards: [], members: [] } }
        },
    }
    const args = { project: ids.project, number: 8, body: { title: 'Sample release' } }
    for (const action of ['projectBoard', 'configureBoard', 'createBoardCard', 'readBoardCard', 'editBoardCard', 'commentOnBoardCard', 'unblockBoardCard', 'reviewBoardCard'])
        await handleProjects(http, action, { ...args, enabled: true })
    const base = '/api/spaces/' + ids.space + '/projects/' + ids.project + '/board'
    assert.deepEqual(calls.map(row => row.method + ' ' + row.path.slice(base.length)),
        ['GET ', 'PUT ', 'POST /cards', 'GET /cards/8', 'PUT /cards/8', 'POST /cards/8/comments', 'POST /cards/8/unblock', 'POST /cards/8/review'])
    assert.ok(calls.every(row => row.path.startsWith(base)))
    assert.deepEqual(calls[1].body, { enabled: true })
    assert.deepEqual(calls[4].body, args.body)
    await assert.rejects(handleProjects(http, 'readBoardCard', { ...args, number: '../other' }), /Choose a card/)
    assert.equal(calls.length, 8)
    assert.equal(readProject(project({ boardEnabled: false })).boardEnabled, false)
    assert.equal(readProject(project({})).showProjectBoards, undefined)
    assert.equal(readProject(project({ showProjectBoards: 'true' })).showProjectBoards, undefined)
    assert.equal(readProject(project({ showProjectBoards: true })).showProjectBoards, true)
    await handleProjects(http, 'setBoardPreference', { enabled: false, project: ids.project })
    assert.deepEqual(calls.at(-1), {
        method: 'PUT', path: '/api/spaces/' + ids.space + '/projects/board-preference', body: { enabled: false },
    })
})

test('desk, capture, close, and review actions stay on the selected space', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return { status: 200, value: { ok: true } }
        },
    }
    await handleProjects(http, 'projectsDesk')
    await handleProjects(http, 'captures')
    await handleProjects(http, 'createCapture', { body: { body: 'Note', requestId: ids.file } })
    await handleProjects(http, 'fileCapture', { capture: ids.file, body: { projectId: ids.project } })
    await handleProjects(http, 'discardCapture', { capture: ids.file })
    await handleProjects(http, 'fileWorkFromChat', { thread: ids.thread, body: { body: 'From chat' } })
    await handleProjects(http, 'closeProjectPreview', { project: ids.project })
    await handleProjects(http, 'closeProject', { project: ids.project, body: { cancelRuns: true } })
    await handleProjects(http, 'reopenProject', { project: ids.project })
    await handleProjects(http, 'projectSettings')
    await handleProjects(http, 'saveProjectSettings', { body: { projectQuietDays: 7 } })
    assert.deepEqual(calls.map(row => row.method + ' ' + row.path), [
        'GET /api/spaces/' + ids.space + '/projects/desk',
        'GET /api/spaces/' + ids.space + '/captures',
        'POST /api/spaces/' + ids.space + '/captures',
        'POST /api/spaces/' + ids.space + '/captures/' + ids.file + '/file',
        'POST /api/spaces/' + ids.space + '/captures/' + ids.file + '/discard',
        'POST /api/spaces/' + ids.space + '/threads/' + ids.thread + '/file-work',
        'GET /api/spaces/' + ids.space + '/projects/' + ids.project + '/close-preview',
        'POST /api/spaces/' + ids.space + '/projects/' + ids.project + '/close',
        'POST /api/spaces/' + ids.space + '/projects/' + ids.project + '/reopen',
        'GET /api/spaces/' + ids.space + '/projects/settings',
        'PUT /api/spaces/' + ids.space + '/projects/settings',
    ])
    const denied = {
        spaceId: ids.space,
        async request() {
            return { status: 404, value: { title: 'Project boards are off in this space.', code: 'boards_disabled' } }
        },
    }
    await assert.rejects(handleProjects(denied, 'projectsDesk'), error =>
        error instanceof ProjectProblem && error.code === 'boards_disabled')
})

test('filing a chat never copies the private conversation title', () => {
    const privateTitle = 'Secret launch notes 1844'
    const chatWork = readFileSync(new URL('../src/ChatWork.tsx', import.meta.url), 'utf8')
    const chat = readFileSync(new URL('../src/Chat.tsx', import.meta.url), 'utf8')
    assert.match(chatWork, /const \[body, write\] = useState\(''\)/)
    assert.match(chatWork, /maxLength=\{4000\}/)
    assert.equal(/\btitle\?:/.test(chatWork), false)
    assert.equal(chatWork.includes(privateTitle), false)
    assert.match(chat, /<ChatWork request=\{request\} thread=\{id\}\s+projectId=\{thread\.projectId\} mode=\{filing\}/)
    assert.equal(/<ChatWork[^>]*title=/.test(chat), false)
    const capture = fileWorkPayload(ids.file, 'Remember the notes')
    const filed = fileWorkPayload(ids.file, 'Remember the notes', { id: ids.project, title: 'Launch notes' })
    const submitted = [capture, filed].map(payload => JSON.stringify(payload)).join('\n')
    assert.equal(submitted.includes(privateTitle), false)
    assert.deepEqual(capture, { requestId: ids.file, body: 'Remember the notes' })
    assert.deepEqual(filed, {
        requestId: ids.file, body: 'Remember the notes', projectId: ids.project, title: 'Launch notes',
    })
})
