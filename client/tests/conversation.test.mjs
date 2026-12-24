import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    ConversationProblem,
    messageIdOf,
    reactionKeyOf,
    readReactions,
    readSummary,
    readThread,
    removeReactionOf,
    threadIdOf,
} from '../src/conversation.ts'
import { conversationActions, handleConversation } from '../src/conversationHandlers.ts'
import { readSearchResults, searchBody } from '../src/search.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    thread: '16161616-1616-4161-8161-161616161616',
    otherThread: '17171717-1717-4171-8171-171717171717',
    message: '18181818-1818-4181-8181-181818181818',
    older: '19191919-1919-4191-8191-191919191919',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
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

function hit(overrides = {}) {
    return {
        messageId: ids.message,
        threadId: ids.thread,
        botId: ids.bot,
        botName: 'Helper',
        threadTitle: null,
        inMainConversation: true,
        fromBot: false,
        sentAt: '2026-12-18T12:00:00Z',
        snippet: 'saffron salt',
        matches: [{ start: 0, length: 7 }],
        ...overrides,
    }
}

function thread(overrides = {}) {
    return {
        id: ids.thread,
        botId: ids.bot,
        isMain: true,
        isShared: false,
        lastActivityAt: '2026-12-18T12:00:00Z',
        contextFromPosition: 4,
        ...overrides,
    }
}

test('conversation projections keep the Inbox, Summary, Options, and Chat shapes', () => {
    assert.equal(threadIdOf({ thread: ids.thread }), ids.thread)
    assert.equal(messageIdOf({ message: ids.message }), ids.message)
    assert.equal(searchBody({ query: '  saffron salt  ' }).query, 'saffron salt')
    assert.equal(searchBody({ query: 'saffron', mine: true }).mineOnly, true)
    assert.equal(searchBody({ query: 'saffron' }).mineOnly, false)
    const older = { sentAt: '2026-12-18T11:00:00Z', messageId: ids.older }
    assert.deepEqual(searchBody({ query: 'saffron', before: older }).before, older)
    assert.throws(() => searchBody({ query: 'saffron', before: { sentAt: older.sentAt } }), /could not continue/)
    assert.equal(reactionKeyOf({ reaction: 'love' }), 'love')
    assert.equal(removeReactionOf({ remove: true }), true)
    const page = readSearchResults({
        hits: [hit()],
        window: '30',
        older: { sentAt: '2026-12-18T11:00:00Z', messageId: ids.older },
    })
    assert.deepEqual(page.hits[0], {
        messageId: ids.message,
        threadId: ids.thread,
        botId: ids.bot,
        botName: 'Helper',
        inMainConversation: true,
        fromBot: false,
        sentAt: '2026-12-18T12:00:00Z',
        snippet: 'saffron salt',
        matches: [{ start: 0, length: 7 }],
        delegated: false,
    })
    assert.deepEqual(page.older, { sentAt: '2026-12-18T11:00:00Z', messageId: ids.older })
    const summary = readSummary({ text: 'They planned supper.', messagesCovered: '4', updatedAt: '2026-12-18T12:05:00Z', serverWrites: true })
    assert.deepEqual(summary, {
        text: 'They planned supper.',
        messagesCovered: 4,
        updatedAt: '2026-12-18T12:05:00Z',
        serverWrites: true,
    })
    const empty = readSummary({ text: null, messagesCovered: 0, updatedAt: null, serverWrites: false })
    assert.equal(empty.text, undefined)
    assert.equal(empty.serverWrites, false)
    assert.equal(readThread(thread()).contextFromPosition, 4)
    assert.deepEqual(readReactions([{ key: 'love', count: '2', mine: true }]), [{ key: 'love', count: 2, mine: true }])
})

test('handlers search, summarize, clear, restore, and react on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/threads/search` && method === 'POST') {
            return { status: 200, value: { hits: [hit()], window: 30, older: null } }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/summary` && method === 'GET') {
            return { status: 200, value: { text: 'They planned supper.', messagesCovered: 4, updatedAt: '2026-12-18T12:05:00Z', serverWrites: true } }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/context/clear` && method === 'POST') {
            return { status: 200, value: thread() }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/context/restore` && method === 'POST') {
            return { status: 200, value: thread({ contextFromPosition: null }) }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/reactions` && method === 'GET') {
            return { status: 200, value: [{ key: 'love', count: 1, mine: true }] }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/reactions/love` && method === 'PUT') {
            return { status: 200, value: [{ key: 'love', count: 1, mine: true }] }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/reactions/love` && method === 'DELETE') {
            return { status: 200, value: [] }
        }
        throw new Error(`unexpected ${method} ${path} ${JSON.stringify(body)}`)
    })
    const found = await handleConversation(http, 'search', { query: 'saffron salt', mine: true })
    assert.equal(found.hits[0].snippet, 'saffron salt')
    assert.deepEqual(http.calls[0].body, { query: 'saffron salt', mineOnly: true })
    const summary = await handleConversation(http, 'summary', { thread: ids.thread })
    assert.equal(summary.messagesCovered, 4)
    const cleared = await handleConversation(http, 'clearContext', { thread: ids.thread })
    assert.equal(cleared.contextFromPosition, 4)
    const restored = await handleConversation(http, 'restoreContext', { thread: ids.thread })
    assert.equal(restored.contextFromPosition, undefined)
    const listed = await handleConversation(http, 'reactions', { thread: ids.thread, message: ids.message })
    assert.equal(listed[0].mine, true)
    const added = await handleConversation(http, 'react', { thread: ids.thread, message: ids.message, reaction: 'love' })
    assert.equal(added[0].key, 'love')
    const removed = await handleConversation(http, 'react', {
        thread: ids.thread,
        message: ids.message,
        reaction: 'love',
        remove: true,
    })
    assert.deepEqual(removed, [])
})

test('the transport maps conversation actions through the chosen space and pages older hits', async () => {
    for (const action of conversationActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/search` && init.method === 'POST') {
            const body = JSON.parse(init.body)
            if (body.before) {
                assert.deepEqual(body, {
                    query: 'saffron salt',
                    mineOnly: false,
                    before: { sentAt: '2026-12-18T11:00:00Z', messageId: ids.older },
                })
                return Response.json({ hits: [hit({ messageId: ids.older, snippet: 'older saffron' })], window: 30, older: null })
            }
            assert.deepEqual(body, { query: 'saffron salt', mineOnly: true })
            return Response.json({
                hits: [hit()],
                window: 30,
                older: { sentAt: '2026-12-18T11:00:00Z', messageId: ids.older },
            })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/summary`) {
            return Response.json({ text: null, messagesCovered: 0, updatedAt: null, serverWrites: true })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/context/clear`) {
            return Response.json(thread())
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/context/restore`) {
            return Response.json(thread({ contextFromPosition: null }))
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/reactions` && init.method === 'GET') {
            return Response.json([{ key: 'good', count: 1, mine: false }])
        }
        if (path.endsWith('/reactions/good') && init.method === 'PUT') {
            return Response.json([{ key: 'good', count: 1, mine: true }])
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const first = await request('search', { ...scope, query: 'saffron salt', mine: true })
    assert.equal(first.hits.length, 1)
    assert.equal(first.older.messageId, ids.older)
    const older = await request('search', { ...scope, query: 'saffron salt', before: first.older })
    assert.equal(older.hits[0].snippet, 'older saffron')
    assert.equal(older.older, undefined)
    const summary = await request('summary', { ...scope, thread: ids.thread })
    assert.equal(summary.serverWrites, true)
    const cleared = await request('clearContext', { ...scope, thread: ids.thread })
    assert.equal(cleared.id, ids.thread)
    const restored = await request('restoreContext', { ...scope, thread: ids.thread })
    assert.equal(restored.contextFromPosition, undefined)
    const reactions = await request('reactions', { ...scope, thread: ids.thread, message: ids.message })
    assert.equal(reactions[0].key, 'good')
    const reacted = await request('react', { ...scope, thread: ids.thread, message: ids.message, reaction: 'good' })
    assert.equal(reacted[0].mine, true)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('tenant switching keeps conversation reads inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/threads/search`) {
            await held
            return Response.json({ hits: [hit()], window: 30, older: null })
        }
        if (path === `/api/spaces/${ids.otherSpace}/threads/search`) {
            return Response.json({ hits: [hit({ snippet: 'other space' })], window: 30, older: null })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('search', { ...scope, space: 'outside', query: 'saffron' }), /another space/)
    await assert.rejects(request('search', { ...scope, query: '   ' }), /Say what to look for/)
    await assert.rejects(request('summary', { ...scope, thread: 'not-a-thread' }), /conversation first/)
    await assert.rejects(request('react', { ...scope, thread: ids.thread, message: ids.message, reaction: 'sparkle' }), /reaction first/)
    const pending = request('search', { ...scope, query: 'saffron' })
    const switched = request('search', { ...other, query: 'saffron' })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.hits[0].snippet, 'other space')
})

test('search, context, and reaction refusals keep the server status', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/search`) {
            return problem(429, 'Too many conversation searches are running right now. Try again in a moment.')
        }
        if (path.endsWith('/summary')) return problem(404, 'Not Found')
        if (path.endsWith('/context/clear')) {
            return problem(409, 'Wait for the bot to finish, or stop it, then try again.')
        }
        if (path.endsWith('/context/restore')) return problem(403, 'Only the conversation’s owner may restore its context.')
        if (path.endsWith('/reactions/love')) {
            return problem(400, 'A reaction key is one of: love, good, bad, laugh, emphasis, question.')
        }
        if (path.endsWith('/reactions')) return problem(404, 'Not Found')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('search', { ...scope, query: 'saffron' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 429)
        assert.match(error.message, /Too many conversation searches/)
        return true
    })
    await assert.rejects(request('summary', { ...scope, thread: ids.thread }), (error) => error instanceof ApiError && error.status === 404)
    await assert.rejects(request('clearContext', { ...scope, thread: ids.thread }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 409)
        return true
    })
    await assert.rejects(request('restoreContext', { ...scope, thread: ids.thread }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        return true
    })
    await assert.rejects(request('reactions', { ...scope, thread: ids.thread, message: ids.message }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    await assert.rejects(request('react', { ...scope, thread: ids.thread, message: ids.message, reaction: 'love' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        return true
    })
})

test('unreadable conversation answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/search')) return { status: 200, value: { hits: [{ snippet: 'no ids' }], window: 30, older: null } }
        if (path.endsWith('/summary')) return { status: 200, value: { text: 'x' } }
        if (path.endsWith('/reactions')) return { status: 200, value: [{ key: 'sparkle', count: 1, mine: true }] }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleConversation(http, 'search', { query: 'saffron' }), ConversationProblem)
    await assert.rejects(handleConversation(http, 'summary', { thread: ids.thread }), ConversationProblem)
    await assert.rejects(handleConversation(http, 'reactions', { thread: ids.thread, message: ids.message }), ConversationProblem)
    await assert.rejects(handleConversation(http, 'fork', { thread: ids.thread }), /no HTTP mapping/)
    assert.throws(() => searchBody({ query: 'saffron', before: { sentAt: 'now' } }), ConversationProblem)
})
