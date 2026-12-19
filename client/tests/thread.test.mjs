import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    ThreadProblem,
    botIdOf,
    createProjectIdOf,
    createTitleOf,
    messageIdOf,
    moveProjectIdOf,
    readSidePage,
    readThread,
    sideBeforeOf,
    threadIdOf,
} from '../src/thread.ts'
import { handleThread, threadActions } from '../src/threadHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    thread: '16161616-1616-4161-8161-161616161616',
    side: '18181818-1818-4181-8181-181818181818',
    fork: '19191919-1919-4191-8191-191919191919',
    message: '17171717-1717-4171-8171-171717171717',
    project: '21212121-2121-4121-8121-212121212121',
    run: '22222222-2222-4222-8222-222222222222',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function thread(overrides = {}) {
    return {
        id: ids.thread,
        botId: ids.bot,
        title: 'Plans',
        isMain: false,
        isShared: false,
        lastActivityAt: '2026-12-18T12:00:00Z',
        activeRunId: null,
        projectId: null,
        contextFromPosition: null,
        attention: { waitingForYou: false, hasNew: true, failed: false },
        ...overrides,
    }
}

function ownerSession(role = 'member') {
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

test('thread projections keep the Chat, Inbox, and Side chats screen shapes', () => {
    assert.equal(threadIdOf({ thread: ids.thread }), ids.thread)
    assert.equal(botIdOf({ bot: ids.bot }), ids.bot)
    assert.equal(messageIdOf({ message: ids.message }), ids.message)
    assert.equal(createTitleOf({ name: '  Plans  ' }), 'Plans')
    assert.equal(createProjectIdOf({}), null)
    assert.equal(moveProjectIdOf({}), null)
    assert.equal(moveProjectIdOf({ project: ids.project }), ids.project)
    assert.deepEqual(sideBeforeOf({}), undefined)
    assert.deepEqual(sideBeforeOf({ before: { lastActivityAt: '2026-12-18T12:00:00Z', id: ids.side } }), {
        lastActivityAt: '2026-12-18T12:00:00Z',
        id: ids.side,
    })
    const projected = readThread(thread({ activeRunId: ids.run, projectId: ids.project, contextFromPosition: 4 }))
    assert.deepEqual(projected, {
        id: ids.thread,
        botId: ids.bot,
        isMain: false,
        isShared: false,
        lastActivityAt: '2026-12-18T12:00:00Z',
        title: 'Plans',
        activeRunId: ids.run,
        projectId: ids.project,
        contextFromPosition: 4,
        attention: { waitingForYou: false, hasNew: true, failed: false },
    })
    const cleared = readThread(thread({ title: null, activeRunId: null, projectId: null }))
    assert.equal('title' in cleared, false)
    assert.equal('activeRunId' in cleared, false)
    assert.equal('projectId' in cleared, false)
    const page = readSidePage({
        chats: [thread({ id: ids.side, title: 'Side' })],
        older: { lastActivityAt: '2026-12-17T12:00:00Z', id: ids.thread },
    })
    assert.equal(page.chats[0].id, ids.side)
    assert.deepEqual(page.older, { lastActivityAt: '2026-12-17T12:00:00Z', id: ids.thread })
    assert.equal(readSidePage({ chats: [], older: null }).older, undefined)
})

test('handlers read, create, list, delete, fork, and move on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}` && method === 'GET') {
            return { status: 200, value: thread() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/threads` && method === 'POST') {
            assert.deepEqual(body, { title: 'Plans', projectId: ids.project })
            return { status: 201, value: thread({ id: ids.side, projectId: ids.project }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/side-chats` && method === 'GET') {
            return { status: 200, value: { chats: [thread({ id: ids.side })], older: null } }
        }
        if (
            path ===
                `/api/spaces/${ids.space}/bots/${ids.bot}/side-chats?beforeActivityAt=${encodeURIComponent('2026-12-18T12:00:00Z')}&beforeId=${ids.side}` &&
            method === 'GET'
        ) {
            return { status: 200, value: { chats: [], older: null } }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.side}` && method === 'DELETE') {
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/fork` && method === 'POST') {
            return { status: 201, value: thread({ id: ids.fork, title: 'Fork of Plans' }) }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/project` && method === 'PUT') {
            assert.deepEqual(body, { projectId: null })
            return { status: 200, value: thread({ projectId: null }) }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const opened = await handleThread(http, 'thread', { thread: ids.thread })
    assert.equal(opened.title, 'Plans')
    const created = await handleThread(http, 'create', { bot: ids.bot, name: 'Plans', project: ids.project })
    assert.equal(created.id, ids.side)
    assert.equal(created.projectId, ids.project)
    const listed = await handleThread(http, 'sideChats', { bot: ids.bot })
    assert.equal(listed.chats[0].id, ids.side)
    const older = await handleThread(http, 'sideChats', {
        bot: ids.bot,
        before: { lastActivityAt: '2026-12-18T12:00:00Z', id: ids.side },
    })
    assert.equal(older.chats.length, 0)
    assert.equal(await handleThread(http, 'deleteSide', { thread: ids.side }), undefined)
    const forked = await handleThread(http, 'fork', { thread: ids.thread, message: ids.message })
    assert.equal(forked.id, ids.fork)
    const moved = await handleThread(http, 'move', { thread: ids.thread })
    assert.equal('projectId' in moved, false)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `GET /api/spaces/${ids.space}/threads/${ids.thread}`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/threads`,
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/side-chats`,
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/side-chats?beforeActivityAt=${encodeURIComponent('2026-12-18T12:00:00Z')}&beforeId=${ids.side}`,
            `DELETE /api/spaces/${ids.space}/threads/${ids.side}`,
            `POST /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/fork`,
            `PUT /api/spaces/${ids.space}/threads/${ids.thread}/project`,
        ],
    )
})

test('the transport maps thread screen actions through the chosen space', async () => {
    for (const action of threadActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname + new URL(url).search
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}` && init.method === 'GET') {
            return Response.json(thread())
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/threads` && init.method === 'POST') {
            assert.deepEqual(JSON.parse(init.body), { title: 'Plans', projectId: null })
            return Response.json(thread({ id: ids.side, title: 'Plans' }), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/side-chats` && init.method === 'GET') {
            return Response.json({ chats: [thread({ id: ids.side })], older: null })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.side}` && init.method === 'DELETE') {
            return new Response(null, { status: 204 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/fork` && init.method === 'POST') {
            return Response.json(thread({ id: ids.fork, title: 'Fork of Plans' }), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/project` && init.method === 'PUT') {
            assert.deepEqual(JSON.parse(init.body), { projectId: ids.project })
            return Response.json(thread({ projectId: ids.project }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const opened = await request('thread', { ...scope, thread: ids.thread })
    assert.equal(opened.botId, ids.bot)
    const created = await request('create', { ...scope, bot: ids.bot, name: 'Plans' })
    assert.equal(created.id, ids.side)
    const listed = await request('sideChats', { ...scope, bot: ids.bot })
    assert.equal(listed.chats[0].title, 'Plans')
    await request('deleteSide', { ...scope, thread: ids.side })
    const forked = await request('fork', { ...scope, thread: ids.thread, message: ids.message })
    assert.equal(forked.id, ids.fork)
    const moved = await request('move', { ...scope, thread: ids.thread, project: ids.project })
    assert.equal(moved.projectId, ids.project)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('tenant switching keeps threads inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}`) {
            await held
            return Response.json(thread())
        }
        if (path === `/api/spaces/${ids.otherSpace}/threads/${ids.thread}`) {
            return Response.json(thread({ title: 'Other space chat' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('thread', { ...scope, space: 'outside', thread: ids.thread }), /another space/)
    await assert.rejects(request('thread', { ...scope, thread: 'not-a-thread' }), /conversation first/)
    await assert.rejects(request('create', { ...scope, bot: 'not-a-bot', name: 'Plans' }), /bot of this space/)
    await assert.rejects(request('fork', { ...scope, thread: ids.thread, message: 'not-a-message' }), /message first/)
    const pending = request('thread', { ...scope, thread: ids.thread })
    const switched = request('thread', { ...other, thread: ids.thread })
    release()
    await assert.rejects(pending, /session changed/)
    const opened = await switched
    assert.equal(opened.title, 'Other space chat')
})

test('signed-out, missing, shared, and busy chats keep the server refusal', async () => {
    const closed = createApiTransport({
        mode: 'browser',
        fetch: async () => {
            throw new Error('network')
        },
    })
    await assert.rejects(closed('thread', { account: 'owner@example.com', space: ids.space, thread: ids.thread }), /Sign in before continuing/)
    const scope = { account: 'owner@example.com', space: ids.space }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}` && init.method === 'GET') {
            return problem(404, 'Not Found')
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.side}` && init.method === 'DELETE') {
            return problem(404, 'Not Found')
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/fork`) {
            return problem(409, 'Wait for this reply to finish before starting a side chat from it.')
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/project`) {
            return problem(403, 'Only the conversation’s owner may move it.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('thread', { ...scope, thread: ids.thread }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    await assert.rejects(request('deleteSide', { ...scope, thread: ids.side }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    await assert.rejects(request('fork', { ...scope, thread: ids.thread, message: ids.message }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 409)
        assert.match(error.message, /finish before starting a side chat/)
        return true
    })
    await assert.rejects(request('move', { ...scope, thread: ids.thread, project: ids.project }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        assert.match(error.message, /owner may move/)
        return true
    })
})

test('unreadable thread answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith(`/threads/${ids.thread}`)) return { status: 200, value: { id: ids.thread } }
        if (path.endsWith('/side-chats')) return { status: 200, value: { chats: [{}], older: null } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleThread(http, 'thread', { thread: ids.thread }), ThreadProblem)
    await assert.rejects(handleThread(http, 'sideChats', { bot: ids.bot }), ThreadProblem)
    await assert.rejects(handleThread(http, 'create', { bot: ids.bot }), /Name this chat first/)
    await assert.rejects(handleThread(http, 'move', { thread: ids.thread, project: 'not-a-project' }), /project of this space/)
    await assert.rejects(handleThread(http, 'sideChats', { bot: ids.bot, before: { id: ids.side } }), /cursor is not one/)
    await assert.rejects(handleThread(http, 'history', { thread: ids.thread }), /no HTTP mapping/)
    assert.throws(() => readThread({ id: ids.thread, botId: ids.bot }), ThreadProblem)
    assert.throws(() => readSidePage({ chats: 'nope' }), ThreadProblem)
})
