import test from 'node:test'
import assert from 'node:assert/strict'
import { inspect } from 'node:util'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import { canUseScreen, screenUnavailable, screenPoint, typedPieces, ScreenAccessProblem } from '../src/screenAccess.ts'
import { screenAccessActions } from '../src/screenAccessHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    bot: '22222222-2222-4222-8222-222222222222',
    otherBot: '55555555-5555-4555-8555-555555555555',
    run: '33333333-3333-4333-8333-333333333333',
    call: '44444444-4444-4444-8444-444444444444',
}
const scope = { account: 'owner@example.com', space: ids.space }
const target = { ...scope, bot: ids.bot }
// Made for this run of the tests only.
const typed = `test-${crypto.randomUUID()}`
const sandbox = `/api/spaces/${ids.space}/bots/${ids.bot}/sandbox`
const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3])
const pictureUri = `data:image/png;base64,${Buffer.from(png).toString('base64')}`

const picture = () => new Response(png, { headers: { 'content-type': 'image/png' } })
const accepted = () => new Response(null, { status: 204 })

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

function sandboxStatus(extras = {}) {
    return {
        available: true,
        hasSandbox: true,
        state: 'running',
        lastUsedAt: null,
        desktop: true,
        botWorking: false,
        desktopOffered: true,
        hold: null,
        ...extras,
    }
}

function held() {
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    let arrive
    const arrived = new Promise((resolve) => {
        arrive = resolve
    })
    return { gate, release, arrive, arrived }
}

/** A signed-in transport over a fake server. `routes` maps "METHOD /path?query" to a response. */
async function signedIn(routes, mode = 'browser') {
    const calls = []
    const request = createApiTransport({
        mode,
        store: mode === 'device' ? memoryStore() : undefined,
        readAntiforgery: () => 'token',
        async fetch(url, init) {
            const { pathname, search } = new URL(url)
            if (pathname === '/api/antiforgery') {
                return Response.json({}, { headers: { 'set-cookie': 'XSRF-TOKEN=token' } })
            }
            if (pathname === '/api/sign-in') {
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
            if (pathname === '/api/native/session') {
                return Response.json({ accessToken: 'access', refreshToken: 'refresh', expiresIn: 3600 })
            }
            const route = `${init.method} ${pathname}${search}`
            calls.push({
                route,
                body: init.body === undefined ? undefined : JSON.parse(init.body),
                headers: init.headers,
                signal: init.signal,
            })
            if (route.startsWith(`GET /api/spaces/${ids.otherSpace}/runs/waiting`)) {
                return Response.json({ calls: [], next: null })
            }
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

const frameRoute = `POST ${sandbox}/screen?wake=false`
const inputRoute = `POST ${sandbox}/input`
const sentTo = (calls, route) => calls.filter((item) => item.route === route)

test('the status reports who holds the screen, and only what the server says', async () => {
    for (const action of screenAccessActions) assert.ok(implementedActions.includes(action))
    let hold = { runId: ids.run, forYou: true, since: '2026-01-02T03:04:05Z' }
    const { request } = await signedIn({ [`GET ${sandbox}`]: () => Response.json(sandboxStatus({ hold })) })

    const status = await request('screenStatus', target)
    assert.deepEqual(status.hold, { run: ids.run, forYou: true, since: '2026-01-02T03:04:05Z' })
    assert.equal(status.desktop, true)
    hold = null
    assert.equal((await request('screenStatus', target)).hold, null)
    hold = { runId: ids.run }
    await assert.rejects(request('screenStatus', target), ScreenAccessProblem)
})

test('a screenshot is a PNG data URI and does not wake a paused sandbox unless asked', async () => {
    const wakeRoute = `POST ${sandbox}/screen?wake=true`
    const { request, calls } = await signedIn({ [frameRoute]: picture, [wakeRoute]: picture })

    const frame = await request('screenFrame', target)
    assert.equal(frame.screenshot, pictureUri)
    assert.deepEqual([frame.width, frame.height, typeof frame.view], [1024, 768, 'string'])
    await request('screenFrame', { ...target, wake: true })
    assert.deepEqual(calls.map((item) => item.route), [frameRoute, wakeRoute])
    assert.equal(calls[0].headers.get('x-xsrf-token'), 'token')
    assert.equal(calls[0].headers.get('authorization'), null)
})

test('a device session reads the screen with its bearer and no antiforgery token', async () => {
    const { request, calls } = await signedIn({ [frameRoute]: picture }, 'device')
    await request('screenFrame', target)
    assert.equal(calls[0].headers.get('authorization'), 'Bearer access')
    assert.equal(calls[0].headers.get('x-xsrf-token'), null)
})

test('an answer that is not the screen is refused, with the reason when the server gives one', async () => {
    const failures = [
        [() => new Response('<p>no</p>', { status: 200 }), undefined, /Couldn’t read the screen/],
        [() => problem(409, 'The sandbox is paused.'), 409, /^The sandbox is paused\.$/],
        [() => problem(403, 'Forbidden'), 403, /owners and admins/],
        [() => new Response(null, { status: 404 }), 404, /not here/],
        [() => problem(500, 'boom'), 500, /Couldn’t read the screen/],
        [() => { throw new Error('boom') }, undefined, /Couldn’t read the screen/],
    ]
    for (const [respond, status, message] of failures) {
        const { request, calls } = await signedIn({ [frameRoute]: respond })
        const error = await refusedWith(request('screenFrame', target))
        assert.equal(error.status, status)
        assert.match(error.message, message)
        assert.equal(calls.length, 1)
    }
})

test('each input goes once with only its own fields, aimed at a picture', async () => {
    const { request, calls } = await signedIn({ [frameRoute]: picture, [inputRoute]: accepted })
    const { view } = await request('screenFrame', target)
    const inputs = [
        [{ kind: 'click', x: 1, y: 2, button: 'right', twice: true, text: 'no' }, { kind: 'click', x: 1, y: 2, button: 'right', twice: true }],
        [{ kind: 'down', x: 3, y: 4 }, { kind: 'down', x: 3, y: 4 }],
        [{ kind: 'move', x: 5, y: 6 }, { kind: 'move', x: 5, y: 6 }],
        [{ kind: 'up', x: 7, y: 8 }, { kind: 'up', x: 7, y: 8 }],
        [{ kind: 'drag', x: 0, y: 0, x2: 1023, y2: 767 }, { kind: 'drag', x: 0, y: 0, x2: 1023, y2: 767 }],
        [{ kind: 'scroll', direction: 'down', amount: 3 }, { kind: 'scroll', direction: 'down', amount: 3 }],
        [{ kind: 'type', text: 'a\tb\n🔑' }, { kind: 'type', text: 'a\tb\n🔑' }],
        [{ kind: 'key', keys: [' Ctrl ', 'c'] }, { kind: 'key', keys: ['ctrl', 'c'] }],
        [{ kind: 'open_terminal' }, { kind: 'open_terminal' }],
    ]
    for (const [args, body] of inputs) {
        assert.equal(await request('screenInput', { ...target, view, ...args }), undefined)
        assert.deepEqual(sentTo(calls, inputRoute).at(-1).body, body)
    }
    assert.equal(sentTo(calls, inputRoute).length, inputs.length)
})

test('input the server would refuse, or with no current picture, never leaves the client', async () => {
    const { request, calls } = await signedIn({ [frameRoute]: picture })
    const { view } = await request('screenFrame', target)
    for (const bad of [
        { kind: 'click', x: 1024, y: 0 },
        { kind: 'click', x: 0, y: 1.5 },
        { kind: 'click', x: 0, y: 0, button: 'back' },
        { kind: 'up', x: 1 },
        { kind: 'type', text: '' },
        { kind: 'type', text: `${typed}\r` },
        { kind: 'type', text: 'a'.repeat(2001) },
        { kind: 'key', keys: [] },
        { kind: 'key', keys: ['hyper'] },
        { kind: 'scroll', direction: 'in' },
        { kind: 'scroll', direction: 'up', amount: 21 },
        { kind: 'password', text: typed },
        { kind: 'release_held' },
        { kind: 'open_terminal', view: undefined },
        { kind: 'up', x: 1, y: 1, view: undefined },
        { kind: 'open_terminal', bot: ids.otherBot },
    ]) {
        const error = await refusedWith(request('screenInput', { ...target, view, ...bad }))
        assert.equal(error instanceof ScreenAccessProblem, true)
        assert.equal(error.message.includes(typed), false)
    }
    assert.equal(sentTo(calls, inputRoute).length, 0)
})

test('letting go where the pointer is needs no picture', async () => {
    const { request, calls } = await signedIn({ [inputRoute]: accepted })
    await request('screenInput', { ...target, kind: 'up', button: 'left' })
    assert.deepEqual(calls[0].body, { kind: 'up', button: 'left' })
})

test('a failed input is not retried, repeats no typed text, and needs a new picture', async () => {
    const failures = [
        [() => problem(400, typed), 400, /refused this input/],
        [() => problem(403, typed), 403, /owners and admins/],
        [() => problem(409, typed), 409, /did not take this input/],
        [() => problem(500, typed), 500, /not known whether/],
        [() => new Response(typed, { status: 200 }), 0, /not known whether/],
        [() => { throw new TypeError(typed) }, 0, /not known whether/],
    ]
    for (const [respond, status, message] of failures) {
        const { request, calls } = await signedIn({ [frameRoute]: picture, [inputRoute]: respond })
        const { view } = await request('screenFrame', target)
        const args = { ...target, view, kind: 'type', text: typed }
        const error = await refusedWith(request('screenInput', args))
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, status)
        assert.match(error.message, message)
        assert.equal(inspect(error, { showHidden: true, depth: 8 }).includes(typed), false)
        await assert.rejects(request('screenInput', args), /Look at the screen again/)
        assert.equal(sentTo(calls, inputRoute).length, 1)
    }
})

test('a refused click keeps the server’s sentence', async () => {
    const title = 'Another person is holding that mouse button on this screen.'
    const { request } = await signedIn({ [frameRoute]: picture, [inputRoute]: () => problem(409, title) })
    const { view } = await request('screenFrame', target)
    const error = await refusedWith(request('screenInput', { ...target, view, kind: 'down', x: 1, y: 1 }))
    assert.equal(error.message, title)
})

test('one input is sent at a time, and only letting go waits its turn', async () => {
    const first = held()
    let count = 0
    const { request, calls } = await signedIn({
        [frameRoute]: picture,
        [inputRoute]: async () => {
            if (++count === 1) {
                first.arrive()
                await first.gate
            }
            return accepted()
        },
    })
    const { view } = await request('screenFrame', target)
    const down = request('screenInput', { ...target, view, kind: 'down', x: 1, y: 1 })
    await first.arrived
    await assert.rejects(request('screenInput', { ...target, view, kind: 'move', x: 2, y: 2 }), /still being sent/)
    const up = request('screenInput', { ...target, view, kind: 'up' })
    assert.equal(sentTo(calls, inputRoute).length, 1)
    first.release()
    await Promise.all([down, up])
    assert.deepEqual(sentTo(calls, inputRoute).map((item) => item.body.kind), ['down', 'up'])
})

test('a view left open in another space or account reads and sends nothing', async () => {
    const { request, calls } = await signedIn({})
    await request('waiting', { ...scope, space: ids.otherSpace })
    calls.length = 0
    for (const action of screenAccessActions) {
        await assert.rejects(request(action, { ...target, kind: 'up' }), /another space/)
        await assert.rejects(request(action, { ...target, account: 'else@example.com', space: ids.otherSpace }), /another account/)
    }
    assert.equal(calls.length, 0)
})

test('a picture from before a space switch cannot aim input after returning', async () => {
    const { request, calls } = await signedIn({ [frameRoute]: picture })
    const { view } = await request('screenFrame', target)
    await request('waiting', { ...scope, space: ids.otherSpace })
    await request('logout', {})
    await request('login', { address: 'https://drover.example', email: 'owner@example.com', password: 'example-password' })
    await assert.rejects(request('screenInput', { ...target, view, kind: 'open_terminal' }), /Look at the screen again/)
    assert.equal(sentTo(calls, inputRoute).length, 0)
})

test('a space switch drops a screenshot on its way and leaves a sent input unknown', async () => {
    const shot = held()
    const send = held()
    let frames = 0
    const { request, calls } = await signedIn({
        [frameRoute]: async () => {
            if (++frames === 1) return picture()
            shot.arrive()
            await shot.gate
            return picture()
        },
        [inputRoute]: async () => {
            send.arrive()
            await send.gate
            return accepted()
        },
    })
    const { view } = await request('screenFrame', target)
    const frame = refusedWith(request('screenFrame', target))
    const input = refusedWith(request('screenInput', { ...target, view, kind: 'open_terminal' }))
    await Promise.all([shot.arrived, send.arrived])
    await request('waiting', { ...scope, space: ids.otherSpace })
    assert.equal(sentTo(calls, frameRoute)[1].signal.aborted, true)
    shot.release()
    send.release()
    const dropped = await frame
    assert.match(dropped.message, /session changed/)
    assert.equal(inspect(dropped, { depth: 8 }).includes(pictureUri.slice(22)), false)
    assert.match((await input).message, /not known whether/)
})

test('handing the screen back ends input aimed at earlier pictures', async () => {
    const handback = `POST /api/spaces/${ids.space}/tool-calls/${ids.call}/handback`
    const { request, calls } = await signedIn({
        [frameRoute]: picture,
        [handback]: () => problem(409, 'This call is no longer waiting for an answer.'),
    })
    const { view } = await request('screenFrame', target)
    await refusedWith(request('handBack', { ...scope, call: ids.call, done: true }))
    await assert.rejects(request('screenInput', { ...target, view, kind: 'open_terminal' }), /Look at the screen again/)
    assert.equal(sentTo(calls, inputRoute).length, 0)
})

test('a target on a scaled picture stays inside the sandbox grid', () => {
    for (const width of [324, 754, 1024]) {
        const height = width * 3 / 4
        assert.deepEqual(screenPoint(width / 2, height / 2, width, height), { x: 512, y: 384 })
        assert.deepEqual(screenPoint(width, height, width, height), { x: 1023, y: 767 })
        assert.deepEqual(screenPoint(0, 0, width, height), { x: 0, y: 0 })
        assert.equal(screenPoint(width + 1, 0, width, height), undefined)
    }
    assert.equal(screenPoint(-1, 0, 10, 10), undefined)
    assert.equal(screenPoint(NaN, 0, 10, 10), undefined)
    assert.equal(screenPoint(0, 0, 0, 0), undefined)
})

test('only an owner or admin may open a waiting screen', () => {
    for (const role of ['owner', 'admin']) assert.ok(canUseScreen(role))
    for (const role of ['member', '', 'unknown', undefined]) assert.equal(canUseScreen(role), false)
})

test('opening a screen requires an existing desktop, including one that can be resumed', () => {
    for (const state of ['running', 'paused']) {
        assert.equal(screenUnavailable(sandboxStatus({ state })), undefined)
    }
    for (const change of [
        { state: 'starting' }, { state: 'replacing' }, { state: 'none' }, { state: 'unknown' },
        { hasSandbox: false }, { desktop: false }, { desktopOffered: false }, { available: false },
    ]) {
        assert.ok(screenUnavailable(sandboxStatus(change)))
    }
})

test('a long paste is typed in parts the server takes, and text it refuses is never sent', () => {
    assert.deepEqual(typedPieces('one\r\ntwo\rthree'), ['one\ntwo\nthree'])
    const long = 'a'.repeat(1999) + '😀' + 'b'.repeat(2500)
    const pieces = typedPieces(long)
    assert.equal(pieces.join(''), long)
    assert.deepEqual(pieces.map((piece) => piece.length), [1999, 2000, 502])
    assert.deepEqual(typedPieces(''), [])
    for (const bad of ['\u001b[31m', 'a\ud83d', 'a'.repeat(64_001)]) assert.equal(typedPieces(bad), undefined)
})
