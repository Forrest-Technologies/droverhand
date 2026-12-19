import { actions } from '../src/messageActions.ts'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    TurnProblem,
    messageIdOf,
    readRemoved,
    readRetriedRun,
    readRewrittenMessage,
    readStartedRun,
    readTurnMessage,
    runIdOf,
    textOf,
    threadIdOf,
    wasOf,
} from '../src/turnActions.ts'
import { handleTurnActions, turnActions } from '../src/turnActionHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    thread: '11111111-1111-4111-8111-111111111111',
    bot: '22222222-2222-4222-8222-222222222222',
    userMessage: '33333333-3333-4333-8333-333333333333',
    reply: '34343434-3434-4343-8343-343434343434',
    edited: '35353535-3535-4353-8353-353535353535',
    queued: '36363636-3636-4363-8363-363636363636',
    earlier: '37373737-3737-4373-8373-373737373737',
    run: '44444444-4444-4444-8444-444444444444',
    nextRun: '45454545-4545-4454-8454-454545454545',
    retryRun: '46464646-4646-4464-8464-464646464646',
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

function userMessage(overrides = {}) {
    return {
        id: ids.userMessage,
        role: 'user',
        position: 1,
        parts: [{ kind: 'text', text: 'Plan the week.' }],
        createdAt: '2026-12-18T15:04:00.000Z',
        authorUserId: 'owner',
        ...overrides,
    }
}

function reply(overrides = {}) {
    return {
        id: ids.reply,
        role: 'assistant',
        position: 2,
        parts: [{ kind: 'text', text: 'Here is a plan.' }],
        createdAt: '2026-12-18T15:05:00.000Z',
        runId: ids.run,
        runPrincipalUserId: 'owner',
        ...overrides,
    }
}

function queued(overrides = {}) {
    return userMessage({
        id: ids.queued,
        position: null,
        parts: [{ kind: 'text', text: 'Also check Friday.' }],
        steers: false,
        steerableRunId: ids.run,
        ...overrides,
    })
}

function started(message, runId) {
    return { message, run: { id: runId, status: 'queued', threadId: ids.thread, botId: ids.bot, rootRunId: runId, attempt: 1 } }
}

function summary(overrides = {}) {
    return {
        id: ids.retryRun,
        threadId: ids.thread,
        botId: ids.bot,
        rootRunId: ids.retryRun,
        status: 'queued',
        statusReason: null,
        error: null,
        attempt: 2,
        lastEventSeq: 0,
        startedAt: '2026-12-18T15:10:00.000Z',
        finishedAt: null,
        ...overrides,
    }
}

function sse(seq, type, data, runId) {
    const stored = {
        seq,
        runId,
        type,
        data: JSON.stringify(data),
        createdAt: '2026-12-18T15:10:01.000Z',
    }
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(stored)}\n\n`
}

test('turn projections keep the Chat and Runs screen shapes', () => {
    assert.equal(threadIdOf({ thread: ids.thread }), ids.thread)
    assert.equal(messageIdOf({ message: ids.reply }), ids.reply)
    assert.equal(runIdOf({ run: ids.run }), ids.run)
    assert.equal(textOf({ text: '  Plan Friday.  ' }), '  Plan Friday.  ')
    assert.equal(wasOf({ was: 'Here is a plan.' }), 'Here is a plan.')
    assert.equal(wasOf({}), undefined)
    assert.equal(readStartedRun(started(userMessage(), ids.nextRun)), ids.nextRun)
    const rewritten = readTurnMessage(reply({ parts: [{ kind: 'text', text: 'Here is Friday.' }], edited: true }), 'owner')
    assert.equal(rewritten.id, ids.reply)
    assert.equal(rewritten.text, 'Here is Friday.')
    assert.equal(rewritten.edited, true)
    const steered = readTurnMessage(queued({ steers: true, steerableRunId: null }), 'owner')
    assert.equal(steered.pending, true)
    assert.equal(steered.steers, true)
    assert.deepEqual(readRemoved({ ids: [ids.reply, ids.userMessage], undoUntil: '2026-12-18T15:20:00.000Z' }), {
        ids: [ids.reply, ids.userMessage],
        undoUntil: '2026-12-18T15:20:00.000Z',
    })
    assert.deepEqual(readRemoved({ ids: [ids.queued], undoUntil: null }), { ids: [ids.queued], undoUntil: null })
    const retried = readRetriedRun(summary())
    assert.equal(retried.id, ids.retryRun)
    assert.equal(retried.threadId, ids.thread)
    assert.equal(retried.attempt, 2)
})

test('handlers map React turn actions onto the managed v1 routes', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}` && method === 'PUT') {
            assert.deepEqual(body, { text: 'Here is Friday.', was: 'Here is a plan.' })
            return { status: 200, value: reply({ parts: [{ kind: 'text', text: 'Here is Friday.' }], edited: true }) }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.userMessage}/edit` && method === 'POST') {
            assert.deepEqual(body, { text: 'Plan Friday.' })
            return { status: 202, value: started(userMessage({ id: ids.edited, parts: [{ kind: 'text', text: 'Plan Friday.' }] }), ids.nextRun) }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/regenerate` && method === 'POST') {
            assert.equal(body, undefined)
            return { status: 202, value: started(userMessage(), ids.nextRun) }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}` && method === 'DELETE') {
            return { status: 200, value: { ids: [ids.reply], undoUntil: '2026-12-18T15:20:00.000Z' } }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/restore` && method === 'POST') {
            assert.equal(body, undefined)
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.earlier}/show` && method === 'POST') {
            assert.equal(body, undefined)
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}/retry` && method === 'POST') {
            assert.equal(body, undefined)
            return { status: 202, value: summary() }
        }
        if (
            path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.queued}/steer?runId=${ids.run}` &&
            method === 'POST'
        ) {
            assert.equal(body, undefined)
            return { status: 200, value: queued({ steers: true, steerableRunId: null }) }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const rewritten = await handleTurnActions(
        http,
        'rewrite',
        { thread: ids.thread, message: ids.reply, text: 'Here is Friday.', was: 'Here is a plan.', run: ids.run },
        'owner',
    )
    assert.equal(rewritten.text, 'Here is Friday.')
    const resent = await handleTurnActions(http, 'resend', { thread: ids.thread, message: ids.userMessage, text: 'Plan Friday.' })
    assert.equal(resent, ids.nextRun)
    const regenerated = await handleTurnActions(http, 'regenerate', {
        thread: ids.thread,
        message: ids.reply,
        text: 'Here is a plan.',
    })
    assert.equal(regenerated, ids.nextRun)
    const removed = await handleTurnActions(http, 'removeTurn', { thread: ids.thread, message: ids.reply })
    assert.deepEqual(removed.ids, [ids.reply])
    assert.equal(await handleTurnActions(http, 'undoTurn', { thread: ids.thread, message: ids.reply }), undefined)
    assert.equal(await handleTurnActions(http, 'showVersion', { thread: ids.thread, message: ids.earlier }), undefined)
    const retried = await handleTurnActions(http, 'retryRun', { run: ids.run })
    assert.equal(retried.id, ids.retryRun)
    const steered = await handleTurnActions(
        http,
        'steerQueued',
        { thread: ids.thread, message: ids.queued, text: 'Also check Friday.', run: ids.run, was: 'Also check Friday.' },
        'owner',
    )
    assert.equal(steered.steers, true)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `PUT /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}`,
            `POST /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.userMessage}/edit`,
            `POST /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/regenerate`,
            `DELETE /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}`,
            `POST /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/restore`,
            `POST /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.earlier}/show`,
            `POST /api/spaces/${ids.space}/runs/${ids.run}/retry`,
            `POST /api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.queued}/steer?runId=${ids.run}`,
        ],
    )
})

test('the transport maps Chat and Runs turn actions through the chosen space', async () => {
    for (const action of turnActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname + new URL(url).search
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}` && init.method === 'PUT') {
            assert.deepEqual(JSON.parse(init.body), { text: 'Here is Friday.', was: 'Here is a plan.' })
            return Response.json(reply({ parts: [{ kind: 'text', text: 'Here is Friday.' }], edited: true }))
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.userMessage}/edit` && init.method === 'POST') {
            return Response.json(started(userMessage({ id: ids.edited }), ids.nextRun), { status: 202 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/regenerate` && init.method === 'POST') {
            assert.equal(init.body, undefined)
            return Response.json(started(userMessage(), ids.nextRun), { status: 202 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.queued}` && init.method === 'DELETE') {
            return Response.json({ ids: [ids.queued], undoUntil: null })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/restore` && init.method === 'POST') {
            return new Response(null, { status: 204 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.earlier}/show` && init.method === 'POST') {
            return new Response(null, { status: 204 })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}/retry` && init.method === 'POST') {
            return Response.json(summary(), { status: 202 })
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.queued}/steer?runId=${ids.run}`) {
            return Response.json(queued({ steers: true }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const rewritten = await request('rewrite', {
        ...scope,
        thread: ids.thread,
        message: ids.reply,
        text: 'Here is Friday.',
        was: 'Here is a plan.',
        run: ids.run,
    })
    assert.equal(rewritten.edited, true)
    assert.equal(await request('resend', { ...scope, thread: ids.thread, message: ids.userMessage, text: 'Plan Friday.' }), ids.nextRun)
    assert.equal(await request('regenerate', { ...scope, thread: ids.thread, message: ids.reply, text: 'Here is a plan.' }), ids.nextRun)
    const removed = await request('removeTurn', { ...scope, thread: ids.thread, message: ids.queued })
    assert.equal(removed.undoUntil, null)
    assert.equal(await request('undoTurn', { ...scope, thread: ids.thread, message: ids.reply }), undefined)
    assert.equal(await request('showVersion', { ...scope, thread: ids.thread, message: ids.earlier }), undefined)
    const retried = await request('retryRun', { ...scope, run: ids.run })
    assert.equal(retried.id, ids.retryRun)
    const steered = await request('steerQueued', {
        ...scope,
        thread: ids.thread,
        message: ids.queued,
        text: 'Also check Friday.',
        run: ids.run,
        was: 'Also check Friday.',
    })
    assert.equal(steered.pending, true)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('refusals keep the server sentence and are not retried', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        writes.push(`${init.method} ${path}`)
        if (path.endsWith('/regenerate')) {
            return problem(409, 'The bot is still working in this conversation. Wait for it to finish, or stop it.')
        }
        if (path.endsWith('/edit')) return problem(403, 'Forbidden')
        if (path.endsWith(`/${ids.reply}`) && init.method === 'PUT') {
            return problem(409, 'The text changed in the meantime.')
        }
        if (path.endsWith('/restore')) return problem(409, 'The conversation moved on after the delete, so it cannot be put back.')
        if (path.endsWith('/retry')) {
            return problem(409, 'This run cannot be tried again because it did not fail or something came after it.')
        }
        if (path.endsWith('/steer')) return problem(409, 'This message is no longer waiting to be sent.')
        if (path.endsWith('/show')) return problem(404, 'Not Found')
        if (init.method === 'DELETE') return problem(409, 'A run took this message already. Wait for it to finish, then delete it.')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        request('regenerate', { ...scope, thread: ids.thread, message: ids.reply }),
        (error) => error instanceof ApiError && error.status === 409 && /still working/.test(error.message),
    )
    await assert.rejects(
        request('resend', { ...scope, thread: ids.thread, message: ids.userMessage, text: 'Plan Friday.' }),
        (error) => error instanceof ApiError && error.status === 403,
    )
    await assert.rejects(
        request('rewrite', { ...scope, thread: ids.thread, message: ids.reply, text: 'Here is Friday.', was: 'Here is a plan.' }),
        (error) => error instanceof ApiError && error.status === 409 && /changed in the meantime/.test(error.message),
    )
    await assert.rejects(
        request('undoTurn', { ...scope, thread: ids.thread, message: ids.reply }),
        (error) => error instanceof ApiError && /moved on/.test(error.message),
    )
    await assert.rejects(
        request('retryRun', { ...scope, run: ids.run }),
        (error) => error instanceof ApiError && /cannot be tried again/.test(error.message),
    )
    await assert.rejects(
        request('steerQueued', { ...scope, thread: ids.thread, message: ids.queued, run: ids.run }),
        (error) => error instanceof ApiError && /no longer waiting/.test(error.message),
    )
    await assert.rejects(
        request('showVersion', { ...scope, thread: ids.thread, message: ids.earlier }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    await assert.rejects(
        request('removeTurn', { ...scope, thread: ids.thread, message: ids.queued }),
        (error) => error instanceof ApiError && /took this message already/.test(error.message),
    )
    assert.equal(writes.length, 8)
    await assert.rejects(request('rewrite', { ...scope, thread: 'not-a-thread', message: ids.reply, text: 'Hi' }), TurnProblem)
    await assert.rejects(request('steerQueued', { ...scope, thread: ids.thread, message: ids.queued }), /run first/)
})

test('repeat steer and show stay harmless, and a second retry keeps the server refusal', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    let retries = 0
    let steers = 0
    let shows = 0
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname + new URL(url).search
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.queued}/steer?runId=${ids.run}`) {
            steers += 1
            return Response.json(queued({ steers: true }))
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.earlier}/show`) {
            shows += 1
            return new Response(null, { status: 204 })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}/retry`) {
            retries += 1
            if (retries === 1) return Response.json(summary(), { status: 202 })
            return problem(409, 'This run cannot be tried again because it did not fail or something came after it.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const firstSteer = await request('steerQueued', { ...scope, thread: ids.thread, message: ids.queued, run: ids.run })
    const secondSteer = await request('steerQueued', { ...scope, thread: ids.thread, message: ids.queued, run: ids.run })
    assert.equal(firstSteer.steers, true)
    assert.equal(secondSteer.id, ids.queued)
    assert.equal(steers, 2)
    await request('showVersion', { ...scope, thread: ids.thread, message: ids.earlier })
    await request('showVersion', { ...scope, thread: ids.thread, message: ids.earlier })
    assert.equal(shows, 2)
    const retried = await request('retryRun', { ...scope, run: ids.run })
    assert.equal(retried.id, ids.retryRun)
    await assert.rejects(request('retryRun', { ...scope, run: ids.run }), (error) => error instanceof ApiError && error.status === 409)
    assert.equal(retries, 2)
})

test('a started turn hands the new run to watch', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const watched = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/regenerate`) {
            return Response.json(started(userMessage(), ids.nextRun), { status: 202 })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}/retry`) {
            return Response.json(summary(), { status: 202 })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.nextRun}/events`) {
            watched.push(ids.nextRun)
            return new Response(sse(1, 'run.queued', { status: 'queued' }, ids.nextRun) + sse(2, 'run.completed', { status: 'completed' }, ids.nextRun), {
                status: 200,
                headers: { 'content-type': 'text/event-stream' },
            })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.retryRun}/events`) {
            watched.push(ids.retryRun)
            return new Response(sse(1, 'run.queued', { status: 'queued' }, ids.retryRun) + sse(2, 'run.completed', { status: 'completed' }, ids.retryRun), {
                status: 200,
                headers: { 'content-type': 'text/event-stream' },
            })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.nextRun}` || path === `/api/spaces/${ids.space}/runs/${ids.retryRun}`) {
            const id = path.endsWith(ids.nextRun) ? ids.nextRun : ids.retryRun
            return Response.json(summary({ id, rootRunId: id, status: 'completed', lastEventSeq: 2, finishedAt: '2026-12-18T15:10:02.000Z' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    }, { sleep: async () => {} })
    const regenerated = await request('regenerate', { ...scope, thread: ids.thread, message: ids.reply })
    const afterReply = await request('watch', { ...scope, run: regenerated, subscription: 7 })
    assert.equal(afterReply.status, 'completed')
    const retried = await request('retryRun', { ...scope, run: ids.run })
    const afterRetry = await request('watch', { ...scope, run: retried.id, subscription: 8 })
    assert.equal(afterRetry.status, 'completed')
    assert.deepEqual(watched, [ids.nextRun, ids.retryRun])
})

test('tenant and session changes keep turn actions inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        seen.push(`${init.method} ${path}`)
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.reply}/regenerate`) {
            await held
            return Response.json(started(userMessage(), ids.nextRun), { status: 202 })
        }
        if (path === `/api/spaces/${ids.otherSpace}/threads/${ids.thread}/messages/${ids.reply}/regenerate`) {
            return Response.json(started(userMessage(), ids.retryRun), { status: 202 })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('regenerate', { ...scope, space: 'outside', thread: ids.thread, message: ids.reply }), /another space/)
    const pending = request('regenerate', { ...scope, thread: ids.thread, message: ids.reply })
    const switched = request('regenerate', { ...other, thread: ids.thread, message: ids.reply })
    release()
    await assert.rejects(pending, /session changed/)
    assert.equal(await switched, ids.retryRun)
    assert.equal(seen.includes(`POST /api/spaces/${ids.otherSpace}/threads/${ids.thread}/messages/${ids.reply}/regenerate`), true)
    await request('logout')
    await assert.rejects(request('rewrite', { ...scope, thread: ids.thread, message: ids.reply, text: 'Hi', was: 'Hello' }), /Sign in|account|space/)
})

test('reply actions follow the run principal and user actions follow the author', () => {
    const question = readTurnMessage(userMessage(), 'owner')
    for (const principal of ['owner', 'another', null, undefined, '']) {
        const answer = readTurnMessage(reply({ runPrincipalUserId: principal, authorUserId: 'owner' }), 'owner')
        const available = actions(answer, [question, answer])
        for (const key of ['regenerate', 'rewrite', 'remove']) {
            assert.equal(available[key], principal === 'owner', key)
        }
    }
    assert.equal(readTurnMessage(userMessage({ runPrincipalUserId: 'another' }), 'owner').owned, true)
    assert.equal(readTurnMessage(userMessage({ runPrincipalUserId: 'another' }), 'another').owned, false)
    assert.equal(readTurnMessage(reply({ runPrincipalUserId: '' }), '').owned, false)
    const omitted = reply({ parts: [{ kind: 'text', text: 'Here is Friday.' }], edited: true })
    delete omitted.runPrincipalUserId
    assert.equal(readTurnMessage(omitted, 'owner').owned, false)
    assert.equal(readRewrittenMessage(omitted, 'owner').owned, true)
    assert.equal(readRewrittenMessage(reply({ runPrincipalUserId: 'another' }), 'owner').owned, false)
})
