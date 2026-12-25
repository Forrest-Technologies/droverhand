import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    ExchangeProblem,
    botIdOf,
    readExchange,
    readExchanges,
} from '../src/exchanges.ts'
import { exchangeActions, handleExchanges } from '../src/exchangeHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    file: '18181818-1818-4181-8181-181818181818',
    thread: '16161616-1616-4161-8161-161616161616',
    message: '17171717-1717-4171-8171-171717171717',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function file(overrides = {}) {
    return {
        id: ids.file,
        name: 'notes.txt',
        contentType: 'text/plain',
        kind: 'text',
        size: 54,
        preview: 'secret first lines',
        caption: 'Shared from the bot',
        ...overrides,
    }
}

function exchange(overrides = {}) {
    return {
        file: file(),
        threadId: ids.thread,
        messageId: ids.message,
        inMainConversation: true,
        fromBot: true,
        sharedAt: '2026-12-18T12:00:00Z',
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

test('exchange projections keep the Files screen shapes and drop preview text', () => {
    assert.equal(botIdOf({ bot: ids.bot }), ids.bot)
    const listed = readExchanges({ entries: [exchange({ versionCount: 1 })], next: null })
    assert.deepEqual(listed.entries[0], {
        file: {
            id: ids.file,
            name: 'notes.txt',
            size: 54,
            contentType: 'text/plain',
            kind: 'text',
            caption: 'Shared from the bot',
        },
        threadId: ids.thread,
        messageId: ids.message,
        fromBot: true,
        inMainConversation: true,
        sharedAt: '2026-12-18T12:00:00Z',
        versionCount: 1,
    })
    assert.equal('preview' in listed.entries[0].file, false)
    const picture = readExchange(
        exchange({
            fromBot: false,
            inMainConversation: false,
            file: file({ kind: 'image', width: 12, height: 8, caption: null, preview: null }),
        }),
    )
    assert.equal(picture.fromBot, false)
    assert.equal(picture.file.width, 12)
    assert.equal(picture.file.caption, undefined)
})

test('handlers list exchanged files on the v1 path and keep the server bound', async () => {
    const extra = Array.from({ length: 3 }, (_, index) =>
        exchange({
            file: file({ id: `18181818-1818-4181-8181-${String(index).padStart(12, '0')}`, name: `file-${index}.txt` }),
            versionCount: 1,
        }),
    )
    const http = client(async ({ method, path }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/files` && method === 'GET') {
            return { status: 200, value: { entries: extra, next: 'cursor' } }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleExchanges(http, 'exchanges', { bot: ids.bot })
    assert.equal(listed.entries.length, 3)
    assert.equal(listed.next, 'cursor')
    assert.equal(listed.entries[0].file.name, 'file-0.txt')
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [`GET /api/spaces/${ids.space}/bots/${ids.bot}/files`],
    )
})

test('the transport maps Files screen exchanges through the chosen space', async () => {
    for (const action of exchangeActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}${new URL(url).search}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/files`) return Response.json({ entries: [exchange({ versionCount: 1 })], next: null })
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('exchanges', { ...scope, bot: ids.bot })
    assert.equal(listed.entries[0].file.name, 'notes.txt')
    assert.equal(listed.entries[0].fromBot, true)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
    assert.ok(seen.every((entry) => !entry.includes('?')))
})

test('another person’s bot and a missing bot stay refusals', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path.endsWith('/files')) return problem(404, 'Not Found')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('exchanges', scope), (error) => error instanceof ApiError && error.status === 404)
})

test('tenant switching keeps exchanged files inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/files`) {
            await held
            return Response.json({ entries: [exchange({ versionCount: 1 })], next: null })
        }
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/files`) {
            return Response.json({ entries: [exchange({ file: file({ name: 'other.txt' }), fromBot: false, versionCount: 1 })], next: null })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('exchanges', { ...scope, space: 'outside', bot: ids.bot }), /another space/)
    await assert.rejects(request('exchanges', { ...scope, bot: 'not-a-bot' }), /bot of this space/)
    const pending = request('exchanges', { ...scope, bot: ids.bot })
    const switched = request('exchanges', { ...other, bot: ids.bot })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.entries[0].file.name, 'other.txt')
})

test('unreadable exchange answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/files')) return { status: 200, value: { entries: [{ file: file() }], next: null } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleExchanges(http, 'exchanges', { bot: ids.bot }), ExchangeProblem)
    await assert.rejects(handleExchanges(http, 'exchanges', {}), /bot of this space/)
    await assert.rejects(handleExchanges(http, 'memory', { bot: ids.bot }), /no HTTP mapping/)
    assert.throws(() => readExchanges({}), ExchangeProblem)
    assert.throws(() => readExchange(exchange({ fromBot: 'yes' })), ExchangeProblem)
})
