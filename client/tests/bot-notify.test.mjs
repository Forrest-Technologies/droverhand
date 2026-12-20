import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { botNotifyActions } from '../src/botNotifyHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    bot: '33333333-3333-4333-8333-333333333333',
}

const path = `/api/spaces/${ids.space}/bots/${ids.bot}/notify`
const scope = { account: 'owner@example.com', space: ids.space }
const read = { ...scope, bot: ids.bot }
const write = { ...read, notifies: false }
const argsFor = { botNotify: read, setBotNotify: write }

function problem(status, title) {
    return Response.json(
        { status, title },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

async function signedIn(routes) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const requested = new URL(url).pathname
            if (requested === '/api/antiforgery') return Response.json({})
            if (requested === '/api/sign-in') {
                return Response.json({
                    userId: 'owner',
                    email: 'owner@example.com',
                    displayName: 'Owner',
                    spaces: [
                        { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'member' },
                        { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'member' },
                    ],
                })
            }
            if (requested === '/api/sign-out') return new Response(null, { status: 204 })
            const route = `${init.method} ${requested}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('the bots.notify actions are registered and match OpenAPI v1', () => {
    const openApi = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const notify = openApi.paths['/api/spaces/{spaceId}/bots/{botId}/notify']
    assert.equal(notify.get.operationId, 'GetBotNotify')
    assert.equal(notify.put.operationId, 'SetBotNotify')
    assert.deepEqual(openApi.components.schemas.BotNotifySetting.required, ['notifies'])
    assert.deepEqual([...botNotifyActions], ['botNotify', 'setBotNotify'])
    for (const action of botNotifyActions) assert.equal(implementedActions.includes(action), true, action)
})

test('reading and saving each send one request that carries only this choice', async () => {
    const { request, calls } = await signedIn({
        [`GET ${path}`]: () => Response.json({ notifies: true, extra: 'ignored' }),
        [`PUT ${path}`]: () => Response.json({ notifies: false }),
    })
    assert.deepEqual(await request('botNotify', read), { notifies: true })
    assert.deepEqual(await request('setBotNotify', { ...write, theme: 'other' }), { notifies: false })
    assert.deepEqual(calls, [
        { route: `GET ${path}`, body: undefined },
        { route: `PUT ${path}`, body: { notifies: false } },
    ])
})

test('a missing bot or choice sends nothing', async () => {
    const { request, calls } = await signedIn({})
    for (const action of botNotifyActions) {
        await assert.rejects(request(action, { ...write, bot: '../secrets' }), /Choose a bot/, action)
    }
    for (const notifies of [undefined, 'false', 0, null]) {
        await assert.rejects(request('setBotNotify', { ...read, notifies }), /may notify you/)
    }
    assert.equal(calls.length, 0)
})

test('a view left open for another space or account sends nothing', async () => {
    const { request, calls } = await signedIn({ [`GET ${path}`]: () => Response.json({ notifies: true }) })
    await request('botNotify', read)
    for (const action of botNotifyActions) {
        const args = argsFor[action]
        await assert.rejects(request(action, { ...args, space: ids.otherSpace }), /belongs to another space/, action)
        await assert.rejects(request(action, { ...args, account: 'x@example.com' }), /belongs to another account/, action)
    }
    assert.equal(calls.length, 1)
})

test('failures are sent once and never repeat server text', async () => {
    let respond
    const { request, calls } = await signedIn({ [`GET ${path}`]: () => respond(), [`PUT ${path}`]: () => respond() })
    const unconfirmed = 'Couldn’t confirm the change. Reload the setting before trying again.'
    const unloaded = 'Couldn’t load this bot’s notification setting. Try again.'
    const cases = [
        [() => problem(401, 'internal'), 401, 'Sign in before continuing.'],
        [() => problem(403, 'internal'), 403, 'The server refused the request.'],
        [() => problem(404, 'internal'), 404, 'That bot or space is no longer available.'],
        [() => problem(503, 'internal'), 503],
        [() => Response.json({ notifies: 'yes' }), 0],
        [() => { throw new TypeError('internal') }, 0],
    ]
    let sent = 0
    for (const [answer, status, message] of cases) {
        respond = answer
        for (const action of botNotifyActions) {
            const expected = message ?? (action === 'botNotify' ? unloaded : unconfirmed)
            await assert.rejects(request(action, argsFor[action]), { status, message: expected }, action)
            assert.equal(calls.length, ++sent)
        }
    }
})

test('an answer that arrives after the space changed or the person signed out is dropped', async () => {
    const changes = [
        (request) => request('bots', { account: scope.account, space: ids.otherSpace }),
        (request) => request('logout'),
    ]
    for (const change of changes) {
        for (const [action, method] of [['botNotify', 'GET'], ['setBotNotify', 'PUT']]) {
            let answer
            let arrived
            const sent = new Promise((resolve) => (arrived = resolve))
            const { request } = await signedIn({
                [`GET /api/spaces/${ids.otherSpace}/bots`]: () => Response.json([]),
                [`${method} ${path}`]: () =>
                    new Promise((resolve) => {
                        answer = resolve
                        arrived()
                    }),
            })
            const pending = assert.rejects(request(action, argsFor[action]), /The session changed\. Try again\./)
            await sent
            await change(request)
            answer(Response.json({ notifies: true }))
            await pending
        }
    }
})
