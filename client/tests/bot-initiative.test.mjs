import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { botInitiativeActions } from '../src/botInitiativeHandlers.ts'
import { memoryStore } from '../src/session.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    bot: '33333333-3333-4333-8333-333333333333',
    entry: '22222222-2222-4222-8222-222222222222',
    feed: '44444444-4444-4444-8444-444444444444',
    otherFeed: '55555555-5555-4555-8555-555555555555',
}

const root = `/api/spaces/${ids.space}/me`
const read = `GET ${root}/initiative?zone=Europe%2FOslo`
const write = `PUT ${root}/initiative`
const pause = `PUT ${root}/initiative/pause`
const plan = `${root}/plan`
const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot, timeZone: 'Europe/Oslo' }

const settings = {
    level: 'suggest',
    sources: ['notes'],
    quietHours: { start: '22:00', end: '06:00', timeZone: 'America/Lima' },
    briefTime: '07:30',
    dailyBudget: { cost: null, tokens: 5000 },
    actAfterUntrusted: 'ask',
    mutedTopics: ['weather'],
    kinds: { morningBrief: false, headsUp: true, readyDraft: false },
    dreamApply: 'review',
}

const wireEntry = {
    id: ids.entry,
    list: 'loops',
    text: 'Send the draft',
    due: '2026-12-22T09:00:00Z',
    source: 'bot',
    sourceRef: 'thread',
    updatedAt: '2026-12-20T08:00:00Z',
}

const wireInitiative = {
    ...settings,
    lead: { botId: ids.bot, name: 'Sample Scout' },
    botAllowed: true,
    deploymentAllowed: true,
    budgetSpent: false,
    spend: { cost: '0.42', currency: 'USD', inputTokens: 900, outputTokens: '100', hasUnpricedCalls: false },
    plan: [],
    changeFeeds: [{ toolId: ids.feed, name: '', connection: '', selected: true }],
    pausedUntil: null,
}

function problem(status, title) {
    return Response.json(
        { status, title },
        { status, headers: { 'content-type': 'application/problem+json' } },
    )
}

async function signedIn(routes, { mode = 'browser' } = {}) {
    const calls = []
    const request = createApiTransport({
        mode,
        store: mode === 'device' ? memoryStore() : undefined,
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const { pathname, search } = new URL(url)
            if (pathname === '/api/antiforgery') return Response.json({})
            if (pathname === '/api/sign-in') {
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
            if (pathname === '/api/native/session') {
                return Response.json({ accessToken: 'access', refreshToken: 'refresh', expiresIn: 600 })
            }
            if (pathname === '/api/sign-out') return new Response(null, { status: 204 })
            const route = `${init.method} ${pathname}${search}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('all initiative actions are registered', () => {
    assert.equal(botInitiativeActions.length, 11)
    for (const action of botInitiativeActions) assert.ok(implementedActions.includes(action), action)
})

test('reading projects the settings, the plan and what was used today', async () => {
    for (const mode of ['browser', 'device']) {
        const { request, calls } = await signedIn(
            {
                [read]: () => Response.json({ ...wireInitiative, plan: [wireEntry] }),
                [`GET ${plan}`]: () => Response.json([wireEntry]),
            },
            { mode },
        )
        const found = await request('botInitiative', scope)
        assert.equal(found.level, 'suggest')
        assert.deepEqual(found.lead, { botId: ids.bot, name: 'Sample Scout' })
        assert.deepEqual(found.plan, [wireEntry])
        assert.equal(found.lastBriefSent, null)
        assert.deepEqual(found.spend, { cost: 0.42, currency: 'USD', tokens: 1000, unpriced: false, zeroCost: false })
        assert.equal(found.limitedUntil, null)
        assert.equal(found.budgetStopReason, undefined)
        assert.deepEqual(await request('botPlan', scope), [wireEntry])
        assert.equal(calls.length, 2)
    }
})

test('reading keeps the budget stop reason and each priced currency subtotal', async () => {
    const resetsAt = '2027-01-05T00:00:00Z'
    let budgetStopReason = 'currency_mismatch'
    let costByCurrency = { USD: 2, EUR: '1.25', GBP: '-0.02', CHF: 0 }
    const { request } = await signedIn({
        [read]: () => Response.json({
            ...wireInitiative,
            dailyBudget: { cost: '5.00', tokens: null },
            budgetSpent: true,
            budgetResetsAt: resetsAt,
            budgetStopReason,
            spend: { ...wireInitiative.spend, cost: '2.00', costByCurrency },
        }),
    })
    const mixed = await request('botInitiative', scope)
    assert.equal(mixed.budgetStopReason, 'currency_mismatch')
    assert.equal(mixed.limitedUntil, resetsAt)
    assert.deepEqual(mixed.spend, {
        cost: 2,
        currency: 'USD',
        costByCurrency: { USD: 2, EUR: 1.25, GBP: -0.02, CHF: 0 },
        tokens: 1000,
        unpriced: false,
        zeroCost: false,
    })

    budgetStopReason = 'limit'
    costByCurrency = null
    const reached = await request('botInitiative', scope)
    assert.equal(reached.budgetStopReason, 'limit')
    assert.equal(reached.spend.costByCurrency, undefined)
})

test('unreadable optional spend details leave the legacy subtotal and reset time available', async () => {
    const resetsAt = '2027-01-05T00:00:00Z'
    let costByCurrency
    const { request } = await signedIn({
        [read]: () => Response.json({
            ...wireInitiative,
            budgetSpent: true,
            budgetResetsAt: resetsAt,
            budgetStopReason: 'future_reason',
            spend: { ...wireInitiative.spend, costByCurrency },
        }),
    })
    for (const invalid of [[], { USD: 2, EUR: 'NaN' }, { USD: 2, EUR: null }, { ['__proto__']: 2 }]) {
        costByCurrency = invalid
        const readback = await request('botInitiative', scope)
        assert.equal(readback.budgetStopReason, undefined)
        assert.equal(readback.limitedUntil, resetsAt)
        assert.deepEqual(readback.spend, { cost: 0.42, currency: 'USD', tokens: 1000, unpriced: false, zeroCost: false })
    }
})

test('a change keeps every setting the person did not touch', async () => {
    const { request, calls } = await signedIn({
        [read]: () => Response.json(wireInitiative),
        [write]: () => Response.json(wireInitiative),
    })
    await request('setBotInitiative', {
        ...scope,
        changes: { level: 'act', kinds: { morningBrief: true }, quietHours: { end: '08:00' } },
    })
    assert.deepEqual(calls.map((call) => call.route), [read, write])
    assert.deepEqual(calls[1].body, {
        ...settings,
        level: 'act',
        kinds: { ...settings.kinds, morningBrief: true },
        quietHours: { ...settings.quietHours, end: '08:00' },
        changeFeeds: [ids.feed],
    })

    await request('setBotInitiative', { ...scope, changes: { dailyBudget: { cost: 2.5 } } })
    assert.deepEqual(calls[3].body.dailyBudget, { cost: 2.5, tokens: null })
})

test('dropping a change feed needs confirmation; keeping it does not', async () => {
    const { request, calls } = await signedIn({
        [read]: () => Response.json(wireInitiative),
        [write]: () => Response.json(wireInitiative),
    })
    const drop = { ...scope, changes: { changeFeeds: [ids.otherFeed] } }
    for (const confirmed of [undefined, false, 'true']) {
        await assert.rejects(request('setBotInitiative', { ...drop, confirmed }), /Confirm removing the change feed/)
    }
    assert.deepEqual(calls.map((call) => call.route), [read, read, read])

    await request('setBotInitiative', { ...scope, changes: { changeFeeds: [ids.feed, ids.otherFeed] } })
    await request('setBotInitiative', { ...drop, confirmed: true })
    assert.deepEqual(calls.at(-1).body.changeFeeds, [ids.otherFeed])
})

test('bad arguments send nothing', async () => {
    const { request, calls } = await signedIn({})
    const entry = { ...scope, entryId: ids.entry }
    for (const [action, args, message] of [
        ['setInitiativeLead', { ...scope, bot: '../x' }, /Choose a bot/],
        ['setInitiativeLead', { ...scope, bot: undefined }, /Choose a bot/],
        ['watchSource', { ...scope, kind: '../mail', on: false }, /Choose your calendar or mail/],
        ['watchSource', { ...scope, kind: 'mail' }, /Choose your calendar or mail/],
        ['botInitiative', { ...scope, timeZone: undefined }, /time zone/],
        ['setBotInitiative', { ...scope }, /valid initiative/],
        ['setBotInitiative', { ...scope, changes: {} }, /something to change/],
        ['setBotInitiative', { ...scope, changes: { levle: 'off' } }, /valid initiative/],
        ['setBotInitiative', { ...scope, changes: { level: 'always' } }, /valid initiative/],
        ['setBotInitiative', { ...scope, changes: { kinds: { headsUp: 'yes' } } }, /valid initiative/],
        ['setBotInitiative', { ...scope, changes: { briefTime: '8am' } }, /hours and minutes/],
        ['pauseBotInitiative', { ...scope }, /paused/],
        ['addBotPlanEntry', { ...scope, list: 'later', text: 'x' }, /goals, upcoming/],
        ['addBotPlanEntry', { ...scope, list: 'goals', text: ' ' }, /Write the plan entry/],
        ['addBotPlanEntry', { ...scope, list: 'goals', text: 'x', due: '2026-12-22T09:00:00' }, /due date/],
        ['changeBotPlanEntry', entry, /something to change/],
        ['changeBotPlanEntry', { ...scope, text: 'x' }, /Choose a plan entry/],
        ['removeBotPlanEntry', entry, /Confirm removing this plan entry/],
    ]) {
        await assert.rejects(request(action, args), message, action)
    }
    assert.equal(calls.length, 0)
})

test('pause, add and remove each send one request', async () => {
    const { request, calls } = await signedIn({
        [pause]: () => Response.json({ ...wireInitiative, pausedUntil: '2026-12-21T00:00:00Z' }),
        [`POST ${plan}`]: () => Response.json(wireEntry, { status: 201 }),
        [`DELETE ${plan}/${ids.entry}`]: () => new Response(null, { status: 204 }),
    })
    const paused = await request('pauseBotInitiative', { ...scope, paused: true })
    assert.equal(paused.pausedUntil, '2026-12-21T00:00:00Z')
    await request('addBotPlanEntry', { ...scope, list: 'loops', text: 'Send the draft', due: null })
    assert.equal(
        await request('removeBotPlanEntry', { ...scope, entryId: ids.entry, confirmed: true }),
        undefined,
    )
    assert.deepEqual(calls.map((call) => call.body), [
        { paused: true, timeZone: 'Europe/Oslo' },
        { list: 'loops', text: 'Send the draft' },
        undefined,
    ])
})

test('making a bot the lead names it once, and a refusal keeps the server’s words', async () => {
    const paused = 'This bot is paused. Resume it before you make it your lead.'
    let respond = () => Response.json({ ...wireInitiative, lead: { botId: ids.feed, name: 'Second' } })
    const { request, calls } = await signedIn({ [`PUT ${root}/initiative/lead`]: () => respond() })
    const moved = await request('setInitiativeLead', { ...scope, bot: ids.feed })
    assert.deepEqual(moved.lead, { botId: ids.feed, name: 'Second' })
    assert.deepEqual(calls[0].body, { botId: ids.feed, timeZone: 'Europe/Oslo' })
    respond = () => problem(400, paused)
    await assert.rejects(request('setInitiativeLead', scope), { status: 400, message: paused })
    assert.equal(calls.length, 2)
})

test('stopping one source names only it, and an older server sends none', async () => {
    let watched
    const { request, calls } = await signedIn({
        [read]: () => Response.json({ ...wireInitiative, watched }),
        [`PUT ${root}/initiative/watched/mail`]: () => {
            watched = [{ kind: 'calendar', on: true }, { kind: 'mail', on: false }, { kind: 'tides', on: true }]
            return Response.json({ ...wireInitiative, watched })
        },
    })
    assert.deepEqual((await request('botInitiative', scope)).watched, [])
    const saved = await request('watchSource', { ...scope, kind: 'mail', on: false })
    assert.deepEqual(saved.watched, [{ kind: 'calendar', on: true }, { kind: 'mail', on: false }])
    assert.deepEqual(calls.at(-1).body, { on: false, timeZone: 'Europe/Oslo' })
})

test('a person with no lead is read, and a lead that cannot be read is refused', async () => {
    let lead = null
    const { request } = await signedIn({ [read]: () => Response.json({ ...wireInitiative, lead }) })
    assert.equal((await request('botInitiative', scope)).lead, null)
    lead = { botId: 'nope', name: 'Sample' }
    await assert.rejects(request('botInitiative', scope), /lead could not be read/)
})

test('changing a plan entry starts from the current one and only sends a due date when asked', async () => {
    const { request, calls } = await signedIn({
        [`GET ${plan}`]: () => Response.json([wireEntry]),
        [`PUT ${plan}/${ids.entry}`]: () => Response.json(wireEntry),
    })
    const entry = { ...scope, entryId: ids.entry }
    await request('changeBotPlanEntry', { ...entry, list: 'goals' })
    await request('changeBotPlanEntry', { ...entry, text: 'Send it today', due: null })
    await request('changeBotPlanEntry', { ...entry, due: '2026-12-23T10:00:00+01:00' })
    assert.deepEqual(
        calls.filter((call) => call.body).map((call) => call.body),
        [
            { list: 'goals', text: 'Send the draft' },
            { list: 'loops', text: 'Send it today', clearDue: true },
            { list: 'loops', text: 'Send the draft', due: '2026-12-23T10:00:00+01:00' },
        ],
    )

    await assert.rejects(request('changeBotPlanEntry', { ...scope, entryId: ids.feed, text: 'x' }), {
        status: 404,
        message: 'That plan entry is no longer there. Reload the plan.',
    })
    assert.equal(calls.length, 7)
})

test('refusals follow the server and nothing is retried', async () => {
    const limit = 'The game plan holds 10 of the 12 characters it may hold, and this entry needs 5.'
    let respond
    const { request, calls } = await signedIn({ [`POST ${plan}`]: () => respond(), [`GET ${plan}`]: () => respond() })
    const args = { ...scope, list: 'goals', text: 'x' }
    const unconfirmed = 'Couldn’t confirm the change. Reload before trying again.'
    for (const [answer, status, message] of [
        [() => problem(400, limit), 400, limit],
        [() => problem(403, 'Forbidden'), 403, 'You don’t have access to initiative in this space.'],
        [() => problem(404, 'Not Found'), 404, 'That bot, plan entry, or space is no longer available.'],
        [() => problem(429, 'Slow down'), 429, 'The server refused the request.'],
        [() => problem(500, 'trace'), 500, unconfirmed],
        [() => Promise.reject(new TypeError('offline')), 0, unconfirmed],
    ]) {
        respond = answer
        const before = calls.length
        await assert.rejects(request('addBotPlanEntry', args), { status, message })
        assert.equal(calls.length, before + 1, message)
    }
    respond = () => problem(503, 'trace')
    await assert.rejects(request('botPlan', scope), { message: 'Couldn’t load from the server. Try again.' })
    respond = () => Response.json([{ ...wireEntry, id: 'nope' }])
    await assert.rejects(request('botPlan', scope), /plan entry could not be read/)
})

test('a view left open for another space or account sends nothing', async () => {
    const { request, calls } = await signedIn({ [`GET ${plan}`]: () => Response.json([]) })
    await request('botPlan', scope)
    for (const action of botInitiativeActions) {
        await assert.rejects(request(action, { ...scope, space: ids.otherSpace }), /another space/, action)
        await assert.rejects(request(action, { ...scope, account: 'x@example.com' }), /another account/, action)
    }
    assert.equal(calls.length, 1)
})

test('a space switch or sign-out between the read and the write stops the write', async () => {
    const changes = [
        (request) => request('bots', { account: scope.account, space: ids.otherSpace }),
        (request) => request('logout'),
    ]
    const flows = [
        ['setBotInitiative', read, wireInitiative, { changes: { level: 'off' } }],
        ['changeBotPlanEntry', `GET ${plan}`, [wireEntry], { entryId: ids.entry, text: 'x' }],
    ]
    for (const change of changes) {
        for (const [action, route, value, extra] of flows) {
            let answer
            let arrived
            const sent = new Promise((resolve) => (arrived = resolve))
            const { request, calls } = await signedIn({
                [`GET /api/spaces/${ids.otherSpace}/bots`]: () => Response.json([]),
                [route]: () =>
                    new Promise((resolve) => {
                        answer = resolve
                        arrived()
                    }),
            })
            const pending = assert.rejects(request(action, { ...scope, ...extra }), {
                message: 'The session changed. Try again.',
            })
            await sent
            await change(request)
            answer(Response.json(value))
            await pending
            assert.equal(calls.some((call) => call.route.startsWith('PUT')), false, action)
        }
    }
})

test('open items, quiet decisions and a message use only the signed-in person’s activity', async () => {
    const empty = { items: [], activity: [] }
    const path = root + '/initiative/activity?'
    const { request, calls } = await signedIn({
        ['GET ' + path + 'view=open']: () => Response.json(empty),
        ['GET ' + path + 'view=quiet']: () => Response.json(empty),
        ['GET ' + path + 'messageId=' + ids.entry]: () => Response.json(empty),
    })
    for (const target of [{ view: 'open' }, { view: 'quiet' }, { message: ids.entry }]) {
        assert.deepEqual(await request('leadActivity', { ...scope, ...target }), empty)
    }
    await assert.rejects(request('leadActivity', { ...scope, message: '../other' }))
    await assert.rejects(request('leadActivity', { ...scope, view: 'someone-else' }))
    assert.equal(calls.length, 3)
})

test('marking an item done requires confirmation and checks the reviewed entry', async () => {
    const done = 'POST ' + plan + '/' + ids.entry + '/done'
    const { request, calls } = await signedIn({
        ['GET ' + plan]: () => Response.json([wireEntry]),
        [done]: () => new Response(null, { status: 204 }),
    })
    const args = { ...scope, entryId: ids.entry }
    await assert.rejects(request('finishPlanEntry', args))
    const [reviewed] = await request('botPlan', scope)
    await assert.rejects(request('finishPlanEntry', { ...args, confirmed: true, reviewed: { ...reviewed, text: 'old' } }), /changed/)
    await request('finishPlanEntry', { ...args, confirmed: true, reviewed })
    assert.equal(calls.filter(c => c.route === done).length, 1)
})

test('morning only keeps the choices for when the person turns it off again', async () => {
    const kinds = { ...settings.kinds, morningBrief: true, morningOnly: true }
    const { request, calls } = await signedIn({
        [read]: () => Response.json(wireInitiative),
        [write]: () => Response.json({ ...wireInitiative, kinds }),
    })
    const saved = await request('setBotInitiative', {
        ...scope, changes: { kinds: { morningBrief: true, morningOnly: true } },
    })
    assert.deepEqual(calls.at(-1).body.kinds, kinds)
    assert.deepEqual(saved.kinds, kinds)
})
