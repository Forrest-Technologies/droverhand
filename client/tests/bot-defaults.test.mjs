import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { implementedActions, createApiTransport } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { BotDefaultsProblem, BotDefaultsUnconfirmed, StaleBotDefaults } from '../src/botDefaults.ts'
import { botDefaultsActions, botDefaultsAdminActions, handleBotDefaults } from '../src/botDefaultsHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    connection: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    other: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    bot: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
}
const base = `/api/spaces/${ids.space}/bot-defaults`
const scope = { account: 'owner@example.com', space: ids.space }
const speak = { connectionId: ids.connection, model: 'speech', voice: 'calm' }
const live = { connectionId: ids.connection, model: 'talk', voice: null }

function defaults(extras = {}) {
    return {
        modelConnectionId: ids.connection,
        model: 'local',
        memoryEnabled: true,
        memoryChangeable: true,
        voice: { speak, live },
        sandboxPolicy: 'private',
        sandboxNetwork: 'off',
        sandboxDesktop: false,
        sandboxChangeable: true,
        maxSteps: 20,
        maxTokens: null,
        maxDelegations: 0,
        limitsChangeable: true,
        ...extras,
    }
}

const state = (extras = {}) => ({ defaults: defaults(extras), openNetworkAllowed: true, desktopAllowed: false })
const change = { botId: ids.bot, botName: 'One', now: 'Remembers people', after: 'Remembers nothing' }
const preview = (setting = 'lock', fingerprint = 'list-1', changes = [change]) => ({ setting, changes, fingerprint })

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
            if (!routes[route]) throw new Error(`unexpected ${route}`)
            return routes[route]()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

/** What a save sends when the server holds `held` and the person loaded `seen`. */
async function saved(edits, held = {}, seen = {}) {
    const { request, calls } = await signedIn({
        [`GET ${base}`]: () => Response.json(state(held)),
        [`PUT ${base}`]: () => Response.json(state()),
    })
    await request('setBotDefaults', { ...scope, edits, previous: defaults(seen) })
    return calls.at(-1).body
}

test('the five actions are the five contract operations', async () => {
    const contract = JSON.parse(readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'))
    const operations = Object.entries(contract.paths)
        .filter(([path]) => path.includes('/bot-defaults'))
        .flatMap(([path, methods]) => Object.keys(methods).map((method) => `${method.toUpperCase()} ${path}`))
        .map((route) => route.replace('{spaceId}', ids.space).replace('{setting}', 'memory'))
    const { request, calls } = await signedIn({
        [`GET ${base}`]: () => Response.json(state()),
        [`PUT ${base}`]: () => Response.json(state()),
        [`POST ${base}/preview`]: () => Response.json(preview()),
        [`GET ${base}/apply/memory`]: () => Response.json(preview('memory')),
        [`POST ${base}/apply`]: () => Response.json([change]),
    })
    const edit = { ...scope, edits: { memoryEnabled: false }, previous: defaults() }
    assert.deepEqual(await request('botDefaults', scope), state())
    assert.deepEqual(await request('previewBotDefaultsSave', edit), preview())
    assert.deepEqual(await request('setBotDefaults', edit), state())
    assert.deepEqual(await request('previewBotDefaults', { ...scope, setting: 'memory' }), preview('memory'))
    const apply = { ...scope, setting: 'memory', fingerprint: 'list-1', confirmed: true }
    assert.deepEqual(await request('applyBotDefaults', apply), [change])
    assert.deepEqual([...new Set(calls.map((call) => call.route))].sort(), operations.sort())
    assert.deepEqual(calls.at(-1).body, { setting: 'memory', fingerprint: 'list-1' })
    for (const action of botDefaultsActions) assert.ok(implementedActions.includes(action))
    // The document the client writes carries exactly the contract's fields.
    const fields = contract.components.schemas.BotDefaultsBody.required
    assert.deepEqual(Object.keys(defaults()).sort(), [...fields].sort())
    assert.deepEqual(Object.keys(calls[2].body).sort(), [...fields].sort())
})

test('a save keeps every field it did not edit, another admin’s change included', async () => {
    const body = await saved({ memoryChangeable: false }, { maxTokens: 900, voice: null, laterField: 'kept' })
    assert.deepEqual(body, {
        defaults: { ...defaults({ maxTokens: 900, voice: null, laterField: 'kept' }), memoryChangeable: false },
        fingerprint: null,
    })
})

test('edits are normalized, and one voice slot leaves the other alone', async () => {
    const edited = await saved({ maxSteps: ' 12 ', maxDelegations: '', model: ' next ', voice: { speak: null } })
    assert.deepEqual(edited.defaults, defaults({ maxSteps: 12, maxDelegations: null, model: 'next', voice: { speak: null, live } }))
    assert.equal((await saved({ voice: { live: null } }, { voice: { speak: null, live } }, { voice: { speak: null, live } })).defaults.voice, null)
    assert.equal((await saved({ voice: null })).defaults.voice, null)
    const cleared = await saved({ model: null, modelConnectionId: '' })
    assert.equal(cleared.defaults.model, null)
    assert.equal(cleared.defaults.modelConnectionId, null)
})

test('an edit over someone else’s change to the same setting is stale and sends no write', async () => {
    const cases = [
        [{ memoryEnabled: false }, {}, { memoryEnabled: true }, null],
        [{ maxSteps: 5 }, { maxSteps: 9 }, {}, ['maxSteps']],
        // A model belongs to its connection, and a network to its sandbox.
        [{ model: 'next' }, { modelConnectionId: ids.other }, {}, ['modelConnectionId']],
        [{ sandboxNetwork: 'open' }, { sandboxPolicy: 'none' }, {}, ['sandboxPolicy']],
        [{ voice: { speak: null } }, { voice: { speak: { ...speak, voice: 'bright' }, live } }, {}, ['voice.speak']],
        [{ voice: { speak: null } }, { voice: { speak, live: null } }, {}, null],
        // Both people chose the same value.
        [{ maxSteps: 9 }, { maxSteps: 9 }, {}, null],
    ]
    for (const [edits, held, seen, fields] of cases) {
        if (!fields) {
            await saved(edits, held, seen)
            continue
        }
        for (const action of ['setBotDefaults', 'previewBotDefaultsSave']) {
            const { request, calls } = await signedIn({ [`GET ${base}`]: () => Response.json(state(held)) })
            await assert.rejects(request(action, { ...scope, edits, previous: defaults(seen) }), (error) => {
                assert.ok(error instanceof StaleBotDefaults)
                assert.deepEqual(error.fields, fields)
                assert.deepEqual(error.current, state(held))
                return true
            })
            assert.deepEqual(calls.map((call) => call.route), [`GET ${base}`])
        }
    }
})

test('a save that brings bots down to a lock needs the current list confirmed', async () => {
    let put = 0
    const answers = [
        () => Response.json(preview('lock', 'list-1'), { status: 409 }),
        () => Response.json(preview('lock', 'list-2', [change, { ...change, botName: 'Two' }]), { status: 409 }),
        () => Response.json(state({ memoryEnabled: false, memoryChangeable: false })),
    ]
    const { request, calls } = await signedIn({
        [`GET ${base}`]: () => Response.json(state()),
        [`PUT ${base}`]: () => answers[put++](),
    })
    const edit = { ...scope, edits: { memoryEnabled: false, memoryChangeable: false }, previous: defaults() }
    const refused = async (args) => {
        const error = await request('setBotDefaults', args).then(() => assert.fail('saved'), (reason) => reason)
        assert.ok(error instanceof BotDefaultsUnconfirmed)
        return error.preview
    }
    const first = await refused(edit)
    assert.equal(first.fingerprint, 'list-1')
    const second = await refused({ ...edit, fingerprint: first.fingerprint, confirmed: true })
    assert.deepEqual(second.changes.map((item) => item.botName), ['One', 'Two'])
    const done = await request('setBotDefaults', { ...edit, fingerprint: second.fingerprint, confirmed: true })
    assert.equal(done.defaults.memoryChangeable, false)
    const puts = calls.filter((call) => call.route.startsWith('PUT'))
    assert.deepEqual(puts.map((call) => call.body.fingerprint), [null, 'list-1', 'list-2'])
})

test('applying to existing bots needs an explicit yes and answers a stale list with the new one', async () => {
    const { request, calls } = await signedIn({
        [`POST ${base}/apply`]: () => Response.json(preview('limits', 'list-2'), { status: 409 }),
    })
    const apply = { ...scope, setting: 'limits', fingerprint: 'list-1' }
    for (const args of [apply, { ...apply, confirmed: 'true' }, { ...scope, setting: 'limits', confirmed: true }]) {
        await assert.rejects(request('applyBotDefaults', args), BotDefaultsProblem)
    }
    assert.deepEqual(calls, [])
    await assert.rejects(request('applyBotDefaults', { ...apply, confirmed: true }), (error) => {
        assert.ok(error instanceof BotDefaultsUnconfirmed)
        assert.deepEqual(error.preview, preview('limits', 'list-2'))
        return true
    })
    assert.equal(calls.length, 1)
})

test('refusals keep their status and the server’s reason', async () => {
    const cases = [
        [problem(403, 'Forbidden'), 403, /owners and admins/],
        [new Response(null, { status: 404 }), 404, /no longer available/],
        [problem(400, 'Choose limits within the space’s run limits.'), 400, /run limits/],
        [problem(409, 'Busy.'), 409, /Busy/],
    ]
    for (const [response, status, message] of cases) {
        const { request } = await signedIn({
            [`GET ${base}`]: () => Response.json(state()),
            [`PUT ${base}`]: () => response,
        })
        await assert.rejects(
            request('setBotDefaults', { ...scope, edits: { maxSteps: 5 }, previous: defaults() }),
            (error) => error instanceof ApiError && error.status === status && message.test(error.message),
        )
    }
})

test('a request left over from another space sends nothing and does not switch back', async () => {
    const elsewhere = `GET /api/spaces/${ids.otherSpace}/bot-defaults`
    const { request, calls } = await signedIn({ [elsewhere]: () => Response.json(state()) })
    const other = { ...scope, space: ids.otherSpace }
    await request('botDefaults', other)
    const args = { edits: { maxSteps: 5 }, previous: defaults(), setting: 'model', fingerprint: 'x', confirmed: true }
    assert.equal(botDefaultsAdminActions.length, 4)
    for (const action of botDefaultsAdminActions) {
        await assert.rejects(request(action, { ...scope, ...args }), /another space/)
    }
    await request('botDefaults', other)
    assert.deepEqual(calls.map((call) => call.route), [elsewhere, elsewhere])
})

test('switching space between the read and the write stops the write', async () => {
    let release
    const held = new Promise((resolve) => { release = resolve })
    let reached
    const arrived = new Promise((resolve) => { reached = resolve })
    const { request, calls } = await signedIn({
        [`GET ${base}`]: async () => {
            reached()
            await held
            return Response.json(state())
        },
        [`GET /api/spaces/${ids.otherSpace}/bot-defaults`]: () => Response.json(state()),
    })
    const pending = request('setBotDefaults', { ...scope, edits: { maxSteps: 5 }, previous: defaults() })
    const refused = assert.rejects(pending, { message: 'The session changed. Try again.' })
    await arrived
    await request('botDefaults', { ...scope, space: ids.otherSpace })
    release()
    await refused
    assert.equal(calls.some((call) => call.route.startsWith('PUT')), false)
})

test('bad edits send nothing and unreadable answers fail closed', async () => {
    const calls = []
    const answers = (value) => ({
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            return { status: 200, value }
        },
    })
    const good = answers(state())
    const bad = [
        undefined, {}, { memoryEnabled: 'no' }, { memoryEnabled: undefined }, { memory: true }, { maxSteps: 0 },
        { maxSteps: 1.5 }, { maxTokens: 'many' }, { maxDelegations: -1 }, { maxTokens: 2_147_483_648 },
        { sandboxPolicy: 'named' }, { sandboxNetwork: 'allowlist' }, { model: 'x'.repeat(201) }, { model: 7 },
        { modelConnectionId: 'nope' }, { voice: {} }, { voice: { speak: { connectionId: ids.connection } } },
    ]
    for (const edits of bad) {
        await assert.rejects(handleBotDefaults(good, 'setBotDefaults', { edits, previous: defaults() }), BotDefaultsProblem)
    }
    await assert.rejects(handleBotDefaults(good, 'setBotDefaults', { edits: { maxSteps: 5 } }), /Load the defaults/)
    for (const setting of ['lock', '../preview', undefined]) {
        await assert.rejects(handleBotDefaults(good, 'previewBotDefaults', { setting }), BotDefaultsProblem)
    }
    assert.deepEqual(calls, [])
    // Half a model pair is only known after the read, and still never written.
    await assert.rejects(
        handleBotDefaults(good, 'setBotDefaults', { edits: { model: null }, previous: defaults() }),
        /together/,
    )
    assert.deepEqual(calls, [`GET ${base}`])
    for (const value of [null, {}, state({ maxSteps: 'many' }), state({ limitsChangeable: undefined })]) {
        await assert.rejects(handleBotDefaults(answers(value), 'botDefaults'), BotDefaultsProblem)
    }
    await assert.rejects(
        handleBotDefaults(answers(preview('voice')), 'previewBotDefaults', { setting: 'model' }),
        BotDefaultsProblem,
    )
})
