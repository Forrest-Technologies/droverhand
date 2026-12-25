import test from 'node:test'
import assert from 'node:assert/strict'
import { inspect } from 'node:util'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { readActivity } from '../src/runDetail.ts'
import { ApiError } from '../src/http.ts'
import { waitingResponseActions } from '../src/waitingResponseHandlers.ts'
import { typingResult, WaitingResponseProblem } from '../src/waitingResponses.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    thread: '11111111-1111-4111-8111-111111111111',
    bot: '22222222-2222-4222-8222-222222222222',
    run: '33333333-3333-4333-8333-333333333333',
    call: '44444444-4444-4444-8444-444444444444',
}
// Made for this run of the tests only.
const secret = `test-${crypto.randomUUID()}`
const scope = { account: 'owner@example.com', space: ids.space }
const target = { ...scope, bot: ids.bot, call: ids.call }
const entry = { ...target, value: secret, x: 10, y: 20 }
const input = `/api/spaces/${ids.space}/bots/${ids.bot}/sandbox/secret-input`
const toolCall = `/api/spaces/${ids.space}/tool-calls/${ids.call}`

function card(extras = {}) {
    return {
        toolCallId: ids.call,
        label: 'Password',
        windowTitle: 'Sign in',
        origin: 'https://example.com',
        x: 10,
        y: '20',
        submit: true,
        width: 1024,
        height: 768,
        screenshot: 'iVBORw0KGgo=',
        ...extras,
    }
}

function summary(extras = {}) {
    return {
        id: ids.run,
        threadId: ids.thread,
        botId: ids.bot,
        rootRunId: ids.run,
        status: 'waiting',
        statusReason: 'awaiting_takeover',
        attempt: 1,
        ...extras,
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

/** A signed-in transport over a fake server. `routes` maps "METHOD /path" to a response. */
async function signedIn(routes) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        async fetch(url, init) {
            const path = new URL(url).pathname
            if (path === '/api/antiforgery') return Response.json({})
            if (path === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
                    ],
                })
            }
            const route = `${init.method} ${path}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond(init)
        },
    })
    await request('login', { address: 'https://drover.example', email: 'owner@example.com', password: 'example-password' })
    return { request, calls }
}

async function refusedWith(promise) {
    try {
        await promise
    } catch (error) {
        return error
    }
    assert.fail('the action should have failed')
}

test('the secret card is read with the call id and shown as a picture', async () => {
    for (const action of waitingResponseActions) assert.ok(implementedActions.includes(action))
    const { request, calls } = await signedIn({ [`POST ${input}/card`]: () => Response.json(card()) })

    assert.deepEqual(await request('secretCard', target), {
        call: ids.call,
        label: 'Password',
        windowTitle: 'Sign in',
        origin: 'https://example.com',
        x: 10,
        y: 20,
        submit: true,
        width: 1024,
        height: 768,
        screenshot: 'data:image/png;base64,iVBORw0KGgo=',
    })
    assert.deepEqual(calls, [{ route: `POST ${input}/card`, body: { toolCallId: ids.call } }])
})

test('a card for another call, or one that cannot be read, is refused', async () => {
    for (const bad of [
        card({ toolCallId: ids.run }),
        card({ screenshot: 'https://example.com/a.png' }),
        card({ x: 1024 }),
        card({ submit: 'yes' }),
        {},
    ]) {
        const { request } = await signedIn({ [`POST ${input}/card`]: () => Response.json(bad) })
        await assert.rejects(request('secretCard', target), WaitingResponseProblem)
    }
})

test('a secret goes once, in the body of its own request, and nothing comes back', async () => {
    const { request, calls } = await signedIn({ [`POST ${input}`]: () => new Response(null, { status: 204 }) })

    assert.equal(await request('sendSecret', entry), undefined)
    assert.deepEqual(calls, [{ route: `POST ${input}`, body: { toolCallId: ids.call, value: secret, x: 10, y: 20 } }])
})

test('a failed secret send is not retried and never repeats the value', async () => {
    const failures = [
        [() => problem(400, `bad ${secret}`), 400, /refused/],
        [() => problem(401, secret), 401, /Sign in again/],
        [() => problem(403, secret), 403, /cannot answer/],
        [() => new Response(null, { status: 404 }), 404, /not here/],
        [() => problem(409, secret), 409, /no longer waiting/],
        [() => problem(429, secret), 429, /Too many/],
        [() => problem(500, secret), 500, /not known whether/],
        [() => Response.json({ value: secret }), 200, /not known whether/],
        [() => new Response(`<p>${secret}</p>`, { status: 200 }), 0, /not known whether/],
        [() => { throw new Error(secret) }, 0, /not known whether/],
        [() => { throw new TypeError(secret) }, 0, /not known whether/],
        [() => { throw Object.assign(new Error(secret), { name: 'AbortError' }) }, 0, /not known whether/],
    ]
    for (const [respond, status, message] of failures) {
        const { request, calls } = await signedIn({ [`POST ${input}`]: respond })
        const error = await refusedWith(request('sendSecret', entry))
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, status)
        assert.match(error.message, message)
        assert.equal(inspect(error, { showHidden: true, depth: 8 }).includes(secret), false)
        assert.equal(calls.length, 1)
    }
})

test('a value or point the server would refuse never leaves the client', async () => {
    const { request, calls } = await signedIn({})
    for (const bad of [
        { value: '' },
        { value: 7 },
        { value: `${secret}\n` },
        { value: `${secret}\u0085` },
        { value: `${secret}\ud800` },
        { value: 'a'.repeat(2001) },
        { x: -1 },
        { x: 1024 },
        { y: 768 },
        { y: 1.5 },
    ]) {
        const error = await refusedWith(request('sendSecret', { ...entry, ...bad }))
        assert.equal(error instanceof WaitingResponseProblem, true)
        assert.equal(error.message.includes(secret), false)
    }
    await assert.rejects(request('sendSecret', { ...entry, bot: '../x' }), /Choose a bot/)
    await assert.rejects(request('sendSecret', { ...entry, call: 'no' }), /Choose a tool call/)
    assert.equal(calls.length, 0)
})

test('characters outside the basic plane are a valid value', async () => {
    const { request, calls } = await signedIn({ [`POST ${input}`]: () => new Response(null, { status: 204 }) })
    await request('sendSecret', { ...entry, value: 'key 🔑' })
    assert.equal(calls[0].body.value, 'key 🔑')
})

test('a stale form in another space sends nothing and does not switch the workspace back', async () => {
    const other = `/api/spaces/${ids.otherSpace}/runs/waiting`
    const { request, calls } = await signedIn({ [`GET ${other}`]: () => Response.json({ calls: [], next: null }) })
    await request('waiting', { ...scope, space: ids.otherSpace })
    calls.length = 0

    await assert.rejects(request('sendSecret', entry), /another space/)
    await assert.rejects(request('takeOver', target), /another space/)
    await assert.rejects(request('handBack', { ...target, done: true }), /another space/)
    assert.equal(calls.length, 0)
})

test('a space switch during a send says the outcome is not known', async () => {
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    let arrived
    const sent = new Promise((resolve) => {
        arrived = resolve
    })
    const { request, calls } = await signedIn({
        [`POST ${input}`]: async () => {
            arrived()
            await held
            return new Response(null, { status: 204 })
        },
        [`GET /api/spaces/${ids.otherSpace}/runs/waiting`]: () => Response.json({ calls: [], next: null }),
    })
    const pending = refusedWith(request('sendSecret', entry))
    await sent
    await request('waiting', { ...scope, space: ids.otherSpace })
    release()
    assert.match((await pending).message, /not known whether/)
    assert.equal(calls.filter((item) => item.route === `POST ${input}`).length, 1)
})

test('take over and hand back post to the tool call and return the run', async () => {
    const { request, calls } = await signedIn({
        [`POST ${toolCall}/takeover`]: () => Response.json(summary()),
        [`POST ${toolCall}/handback`]: () => Response.json(summary({ statusReason: 'awaiting_approval' })),
    })

    assert.equal((await request('takeOver', target)).statusReason, 'awaiting_takeover')
    assert.equal((await request('handBack', { ...target, done: true, note: 'ignored' })).statusReason, 'awaiting_approval')
    await request('handBack', { ...target, done: false, note: '  The page would not load.  ' })
    await request('handBack', { ...target, done: false, note: '   ' })
    await assert.rejects(request('handBack', target), /Say whether it is done/)

    assert.deepEqual(calls, [
        { route: `POST ${toolCall}/takeover`, body: undefined },
        { route: `POST ${toolCall}/handback`, body: { done: true } },
        { route: `POST ${toolCall}/handback`, body: { done: false, note: 'The page would not load.' } },
        { route: `POST ${toolCall}/handback`, body: { done: false } },
    ])
})

test('a refused hand back keeps the server sentence and is sent once', async () => {
    const title = 'A mouse button on this screen could not be let go of, so the screen was not handed back.'
    const { request, calls } = await signedIn({
        [`POST ${toolCall}/handback`]: () => problem(409, title),
        [`POST ${toolCall}/takeover`]: () => problem(403, 'Forbidden'),
    })

    const refused = await refusedWith(request('handBack', { ...target, done: true }))
    assert.equal(refused.status, 409)
    assert.equal(refused.message, title)
    assert.equal((await refusedWith(request('takeOver', target))).status, 403)
    assert.equal(calls.length, 2)
})

test('cancelling a secret request is the ordinary no to the decision route', async () => {
    const { request, calls } = await signedIn({
        [`POST ${toolCall}/decision`]: () => Response.json(summary({ statusReason: 'awaiting_approval' })),
    })
    await request('answer', { ...scope, call: ids.call, approve: false })
    assert.deepEqual(calls, [{ route: `POST ${toolCall}/decision`, body: { approved: false } }])
})

test('only a completed result for this secret call can confirm typing', () => {
    const call = { id: ids.call, toolName: 'computer.ask_secret' }
    const step = {
        toolCallId: call.id, toolName: call.toolName, outcome: 'completed',
        isError: false, preview: JSON.stringify({ typed: true }),
    }
    assert.equal(typingResult([step], call), 'typed')
    assert.equal(typingResult([{ ...step, preview: JSON.stringify({ typed: false, note: secret }) }], call), 'unconfirmed')
    assert.equal(typingResult([], call), 'unknown')
    for (const change of [
        { toolCallId: ids.run }, { toolName: 'computer.handover' }, { outcome: 'running' },
        { isError: true }, { preview: undefined }, { preview: '{' }, { preview: '{"typed":"true"}' },
    ]) {
        assert.equal(typingResult([{ ...step, ...change }], call), 'unknown')
    }
})

test('a helper thread confirms its own sandbox entry with the stored model name', () => {
    const call = { id: ids.call, runId: ids.run, rootRunId: crypto.randomUUID(), toolName: 'computer_ask_secret' }
    const data = { toolCallId: call.id, toolName: 'computer.ask_secret' }
    const events = [
        { runId: call.runId, seq: 1, type: 'tool.requested', data },
        { runId: call.runId, seq: 2, type: 'tool.completed',
            data: { ...data, outcome: 'completed', isError: false, preview: '{"typed":true}' } },
    ]
    assert.equal(typingResult(readActivity(events, call.rootRunId), call), 'unknown')
    const tools = readActivity(events, call.runId)
    assert.equal(typingResult(tools, call), 'typed')
    assert.equal(typingResult(tools, { ...call, id: crypto.randomUUID() }), 'unknown')
    assert.equal(typingResult(tools, { ...call, toolName: 'computer_handover' }), 'unknown')
})
