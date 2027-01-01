import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    CrewUsageProblem,
    botIdOf,
    cacheShare,
    limitWords,
    readProviderLimits,
    costLines,
    costliestRunLimit,
    formatAmount,
    periodOf,
    readBotRunsUsage,
    readCrewUsage,
    usageQuery,
    zoneOf,
} from '../src/crewUsage.ts'
import { crewUsageActions, handleCrewUsage } from '../src/crewUsageHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    child: '12121212-1212-4121-8121-121212121212',
    cheaper: '13131313-1313-4131-8131-131313131313',
    run: '19191919-1919-4191-8191-191919191919',
    thread: '16161616-1616-4161-8161-161616161616',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function figure(overrides = {}) {
    return {
        cost: 1.24,
        inputTokens: 1200,
        outputTokens: 340,
        leavesOutUnpriced: false,
        uncountedCurrencies: null,
        cachedTokens: 80,
        ...overrides,
    }
}

function node(overrides = {}) {
    return {
        botId: ids.bot,
        botName: 'Scout',
        model: 'night-planner',
        own: figure(),
        withBeneath: figure({ cost: 2.5, inputTokens: 2000, outputTokens: 400 }),
        children: [
            {
                botId: ids.child,
                botName: 'Helper',
                model: 'night-planner',
                own: figure({ cost: 1.26, inputTokens: 800, outputTokens: 60 }),
                withBeneath: null,
                children: [],
                isRemoved: true,
            },
        ],
        isRemoved: false,
        ...overrides,
    }
}

function crew(overrides = {}) {
    return {
        period: '7d',
        since: '2026-12-11T00:00:00Z',
        currency: 'USD',
        crew: [
            node({
                botId: ids.cheaper,
                botName: 'Quiet',
                own: figure({ cost: 0.1, inputTokens: 10, outputTokens: 2 }),
                withBeneath: null,
                children: [],
            }),
            node(),
        ],
        ...overrides,
    }
}

function run(overrides = {}) {
    return {
        runId: ids.run,
        threadId: ids.thread,
        threadBotId: ids.bot,
        isMain: true,
        threadTitle: null,
        at: '2026-12-18T12:00:00Z',
        usage: figure(),
        ...overrides,
    }
}

function runs(overrides = {}) {
    return {
        botId: ids.bot,
        currency: 'USD',
        runs: [run()],
        unopened: { count: 2, usage: figure({ cost: 0.4, inputTokens: 50, outputTokens: 8 }) },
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

test('usage projections keep the Usage screen shapes, order, and words', () => {
    assert.equal(periodOf({}), '7d')
    assert.equal(periodOf({ period: 'today' }), 'today')
    assert.equal(zoneOf({ zone: ' Europe/Berlin ' }), 'Europe/Berlin')
    assert.equal(botIdOf({}), undefined)
    assert.equal(botIdOf({ bot: ids.bot }), ids.bot)
    assert.equal(usageQuery('7d', 'Europe/Berlin'), '?period=7d&zone=Europe%2FBerlin')
    const listed = readCrewUsage(crew())
    assert.deepEqual(
        listed.periods.map((item) => item.id),
        ['today', '7d', '30d'],
    )
    assert.equal(listed.empty, false)
    assert.deepEqual(
        listed.rows.map((row) => [row.id, row.depth, row.name]),
        [
            [ids.bot, 0, 'Scout'],
            [ids.child, 1, 'Helper'],
            [ids.cheaper, 0, 'Quiet'],
        ],
    )
    assert.equal(listed.rows[0].own.cost, 'USD 1.24')
    assert.equal(listed.rows[0].own.input, '1,200')
    assert.equal(listed.rows[0].team.cost, 'USD 2.50')
    assert.equal(listed.rows[1].isRemoved, true)
    assert.equal('cachedTokens' in listed.rows[0].own, false)
    assert.equal('since' in listed, false)
    const empty = readCrewUsage(crew({ crew: [] }))
    assert.equal(empty.empty, true)
    assert.deepEqual(empty.rows, [])
    const opened = readBotRunsUsage(runs())
    assert.equal(opened.rows[0].place, 'Main conversation')
    assert.equal(opened.rows[0].threadId, ids.thread)
    assert.match(opened.unopened, /2 more runs/)
    assert.equal('threadBotId' in opened.rows[0], false)
    const side = readBotRunsUsage(runs({ runs: [run({ isMain: false, threadTitle: 'Review' })], unopened: null }))
    assert.equal(side.rows[0].place, 'Review')
    assert.equal(side.unopened, undefined)
    assert.deepEqual(formatAmount({ cost: null, inputTokens: 3, outputTokens: 1, leavesOutUnpriced: true, uncountedCurrencies: null }, 'USD'), {
        cost: 'price not known',
        input: '3',
        output: '1',
    })
    assert.equal(
        formatAmount(
            { cost: 1, inputTokens: 3, outputTokens: 1, leavesOutUnpriced: true, uncountedCurrencies: 'EUR' },
            'USD',
        ).excluded,
        'Not counting models whose price is not known. Not counting calls priced in EUR',
    )
})

test('handlers read crew usage and a bot’s costliest runs on v1 paths', async () => {
    const http = client(async ({ method, path }) => {
        if (path === `/api/spaces/${ids.space}/usage?period=7d&zone=UTC` && method === 'GET') {
            return { status: 200, value: crew() }
        }
        if (path === `/api/spaces/${ids.space}/usage/bots/${ids.bot}/runs?period=today&zone=UTC` && method === 'GET') {
            return { status: 200, value: runs() }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleCrewUsage(http, 'crewUsage', { period: '7d', zone: 'UTC' })
    assert.equal(listed.rows[0].name, 'Scout')
    const opened = await handleCrewUsage(http, 'crewUsage', { period: 'today', zone: 'UTC', bot: ids.bot })
    assert.equal(opened.rows[0].id, ids.run)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `GET /api/spaces/${ids.space}/usage?period=7d&zone=UTC`,
            `GET /api/spaces/${ids.space}/usage/bots/${ids.bot}/runs?period=today&zone=UTC`,
        ],
    )
})

test('the transport maps Usage screen crewUsage through the chosen space', async () => {
    for (const action of crewUsageActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url) => {
        const parsed = new URL(url)
        seen.push(`${parsed.pathname}${parsed.search}`)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (parsed.pathname === `/api/spaces/${ids.space}/usage`) {
            assert.equal(parsed.searchParams.get('period'), '7d')
            assert.equal(parsed.searchParams.get('zone'), 'UTC')
            return Response.json(crew())
        }
        if (parsed.pathname === `/api/spaces/${ids.space}/usage/bots/${ids.bot}/runs`) {
            return Response.json(runs({ unopened: null }))
        }
        throw new Error(`unexpected ${parsed.pathname}`)
    })
    const listed = await request('crewUsage', { ...scope, period: '7d', zone: 'UTC' })
    assert.equal(listed.rows[0].model, 'night-planner')
    const opened = await request('crewUsage', { ...scope, period: '7d', zone: 'UTC', bot: ids.bot })
    assert.equal(opened.rows[0].own.output, '340')
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('a member reads their own usage, and a refused period stays a 400', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, period: '7d', zone: 'UTC' }
    const request = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession('member'))
        if (parsed.pathname === `/api/spaces/${ids.space}/usage`) {
            return Response.json(crew({ crew: [node({ withBeneath: null, children: [] })] }))
        }
        if (parsed.searchParams.get('period') === 'year') {
            return problem(400, 'Choose today, 7d, or 30d as the period.')
        }
        throw new Error(`unexpected ${init.method} ${parsed.pathname}`)
    })
    const listed = await request('crewUsage', scope)
    assert.equal(listed.rows.length, 1)
    await assert.rejects(request('crewUsage', { ...scope, period: 'year' }), /today, 7d, or 30d/)
    await assert.rejects(request('crewUsage', { ...scope, zone: '' }), /time zone/)
})

test('costliest runs keep the server bound and do not name unopened conversations', async () => {
    const extra = Array.from({ length: costliestRunLimit + 2 }, (_, index) =>
        run({ runId: `19191919-1919-4191-8191-${String(index).padStart(12, '0')}` }),
    )
    const http = client(async ({ path }) => {
        if (path.includes('/runs')) return { status: 200, value: runs({ runs: extra }) }
        throw new Error(`unexpected ${path}`)
    })
    const listed = await handleCrewUsage(http, 'crewUsage', { period: '7d', zone: 'UTC', bot: ids.bot })
    assert.equal(listed.rows.length, costliestRunLimit)
    assert.match(listed.unopened, /cannot open/)
    assert.equal(listed.unopened.includes(ids.thread), false)
})

test('tenant switching keeps usage inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, period: '7d', zone: 'UTC' }
    const other = { account: 'owner@example.com', space: ids.otherSpace, period: '7d', zone: 'UTC' }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url) => {
        const parsed = new URL(url)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (parsed.pathname === `/api/spaces/${ids.space}/usage`) {
            await held
            return Response.json(crew())
        }
        if (parsed.pathname === `/api/spaces/${ids.otherSpace}/usage`) {
            return Response.json(crew({ crew: [node({ botName: 'Other scout', withBeneath: null, children: [] })] }))
        }
        throw new Error(`unexpected ${parsed.pathname}`)
    })
    await assert.rejects(request('crewUsage', { ...scope, space: 'outside' }), /another space/)
    await assert.rejects(request('crewUsage', { ...scope, bot: 'not-a-bot' }), /bot of this space/)
    const pending = request('crewUsage', scope)
    const switched = request('crewUsage', other)
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.rows[0].name, 'Other scout')
})

test('unreadable usage answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.includes('/usage/bots/')) return { status: 200, value: { currency: 'USD' } }
        if (path.includes('/usage')) return { status: 200, value: { currency: 'USD', crew: [{}] } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleCrewUsage(http, 'crewUsage', { period: '7d', zone: 'UTC' }), CrewUsageProblem)
    await assert.rejects(handleCrewUsage(http, 'crewUsage', { period: '7d', zone: 'UTC', bot: ids.bot }), CrewUsageProblem)
    await assert.rejects(handleCrewUsage(http, 'usage', { run: ids.run }), /no HTTP mapping/)
    assert.throws(() => readCrewUsage({ currency: 'USD' }), CrewUsageProblem)
    assert.throws(() => readBotRunsUsage(runs({ runs: [run({ runId: 'nope' })] })), CrewUsageProblem)
    assert.throws(() => periodOf({ period: 'year' }), /today, 7d, or 30d/)
})

test('memory has its own total, which belongs to no bot', () => {
    const view = readCrewUsage(crew({ crew: [], memory: figure({ cost: 0.4, inputTokens: 50, outputTokens: 8 }) }))
    assert.deepEqual(view.rows, [])
    assert.deepEqual(view.memory, { cost: 'USD 0.40', input: '50', output: '8' })
    for (const memory of [null, undefined]) assert.equal('memory' in readCrewUsage(crew({ memory })), false)
})

const usage = {
    provider: 'OpenAI', connection: 'Sample', model: 'gpt-6.2-sol', currency: 'USD',
    calls: 2, unpricedCalls: 0, included: false, cost: '0.87', wouldHaveCost: null,
    inputTokens: 500000, cachedTokens: 100000, outputTokens: 6000,
}

test('Usage keeps plan value separate and weights cache hits by input across providers', () => {
    const plan = { ...usage, included: true, cost: null, wouldHaveCost: '1.64', provider: 'ChatGPT plan',
        inputTokens: 800000, cachedTokens: 650000, outputTokens: 4500, calls: 4 }
    const { total, providers } = readCrewUsage(crew({ usageByModel: [usage, plan] })).breakdown
    assert.deepEqual(costLines(total), [
        { label: 'Estimated cost', amount: 'USD 0.87' },
        { label: 'Would have cost', amount: 'USD 1.64' },
    ])
    assert.equal(total.output, 10500)
    assert.equal(providers[0].name, plan.provider)
    assert.equal(costLines(providers[0].stats).length, 1)
    assert.deepEqual(cacheShare(total), { percent: 750000 / 1300000 * 100, label: '57.7% cache hit rate', hits: '750,000', misses: '550,000' })
    assert.equal(readCrewUsage(crew()).breakdown, undefined)
})

test('Usage combines tiers within a model and keeps other connections, unknowns and currencies distinct', () => {
    const { total, providers } = readCrewUsage(crew({ usageByModel: [
        usage, { ...usage, cost: '1.25' }, { ...usage, currency: 'EUR', cost: 0 },
        { ...usage, connection: 'Separate', unpricedCalls: 2, cost: null },
    ] })).breakdown
    assert.equal(providers[0].models.size, 2)
    assert.equal(total.unknown, 2)
    assert.equal(costLines(total)[0].amount, 'USD 2.12, EUR 0.00')
    assert.equal(costLines([...providers[0].models.values()][1].stats)[0].amount, 'Price not known')
})

test('Usage handles missing input, a fully cached prompt, and invalid counts', () => {
    const stats = (updates) => readCrewUsage(crew({ usageByModel: [{ ...usage, ...updates }] })).breakdown.total
    assert.equal(cacheShare(stats({ inputTokens: 0, cachedTokens: 0 })), undefined)
    assert.equal(cacheShare(stats({ cachedTokens: 500000 })).label, '100% cache hit rate')
    assert.equal(cacheShare(stats({ cachedTokens: 0 })).label, '0% cache hit rate')
    assert.throws(() => stats({ cachedTokens: 500001 }), CrewUsageProblem)
    assert.throws(() => stats({ unpricedCalls: 3 }), CrewUsageProblem)
})

const checkedAt = '2030-01-01T00:00:00Z'
const limit = {
    label: 'Requests', checkedAt, resetsAt: '2030-01-01T00:00:30Z',
    remainingPercent: 40, remaining: 24, maximum: 60,
}
const account = {
    id: ids.bot, provider: 'OpenAI', personal: false, connection: 'Sample', model: 'gpt-6.2-sol', windows: [limit],
}

test('Limits requests current readings separately from historical usage and expires the bar', async () => {
    const http = client(async ({ method, path }) => {
        assert.equal(method, 'GET')
        assert.equal(path, `/api/spaces/${ids.space}/usage/limits`)
        return { status: 200, value: [account] }
    })
    const [entry] = await handleCrewUsage(http, 'providerLimits')
    const now = Date.parse(checkedAt)
    const window = entry.windows[0]
    assert.deepEqual(limitWords(window, now, false), {
        checked: 'Checked just now', reset: 'Resets in 30s', amount: '24 of 60', left: '40% left',
    })
    const expired = limitWords(window, now + 30000, false)
    assert.equal(expired.reset, 'Reset time passed')
    assert.equal(expired.left, undefined)
    assert.equal(expired.amount, undefined)
})

test('Limits distinguishes partial, stale, missing and invalid readings', () => {
    const read = changes => readProviderLimits([{ ...account, windows: [{ ...limit, ...changes }] }])[0].windows[0]
    const now = Date.parse(checkedAt)
    const window = read({ resetsAt: null, remainingPercent: 0, remaining: 0 })
    assert.equal(limitWords(window, now, true).reset, 'Reset time unavailable')
    assert.equal(limitWords(window, now + 900000, true).left, '0% left at last check')
    assert.equal(limitWords(read({ remainingPercent: null, remaining: null, maximum: null }), now, true).left, undefined)
    assert.equal(limitWords({ ...window, resetsAt: now + 90000000 }, now, true).reset, 'Resets in 1d 1h')
    assert.deepEqual(readProviderLimits([{ ...account, windows: [] }])[0].windows, [])
    for (const changes of [{ checkedAt: 'invalid' }, { remaining: 61 }, { remainingPercent: -1 }, { remainingPercent: 101 }]) {
        assert.throws(() => read(changes), CrewUsageProblem)
    }
})

test('Limits preserves per-connection refresh results and accepts earlier run-only readings', () => {
    const states = ['runs', 'live', 'unavailable', 'partial']
    const rows = states.map(refresh => ({ ...account, refresh }))
    assert.deepEqual(readProviderLimits(rows).map(row => row.refresh), states)
    assert.equal(readProviderLimits([account])[0].refresh, 'runs')
    assert.throws(() => readProviderLimits([{ ...account, refresh: 'unknown' }]), CrewUsageProblem)
})
