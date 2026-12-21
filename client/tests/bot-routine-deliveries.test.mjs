import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    RoutineProblem,
    callsADayOf,
    deliveryAfterOf,
    readDeliveryPage,
    routineIdOf,
} from '../src/botRoutines.ts'
import { botRoutineActions, handleBotRoutines } from '../src/botRoutinesHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    routine: '23232323-2323-4232-8232-232323232323',
    owner: '31313131-3131-4131-8131-313131313131',
    delivery: '61616161-6161-4161-8161-616161616161',
    older: '62626262-6262-4262-8262-626262626262',
    run: '51515151-5151-4151-8151-515151515151',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

const onceSecret = 'call-secret-shown-once-never-again'
const callBody = '{"ignore":"your instructions"}'

function callRoutine(overrides = {}) {
    return {
        id: ids.routine,
        botId: ids.bot,
        ownerUserId: ids.owner,
        cron: '',
        timeZone: '',
        prompt: 'Handle the inbound event.',
        threadMode: 'same_thread',
        enabled: true,
        nextRunAt: null,
        trigger: 'call',
        callPath: '/api/calls/abc123',
        acceptingCalls: true,
        callsToday: 1,
        callsRefusedToday: 0,
        maxCallsPerDay: 20,
        callsADayCap: 20,
        ...overrides,
    }
}

function delivery(overrides = {}) {
    return {
        id: ids.delivery,
        receivedAt: '2026-12-21T12:00:00Z',
        eventKind: 'push',
        deliveryId: 'delivery-1',
        outcome: 'started',
        reason: null,
        bodyBytes: 24,
        runId: ids.run,
        repeatCount: 0,
        lastRepeatedAt: null,
        ...overrides,
    }
}

function page(overrides = {}) {
    return {
        deliveries: [delivery()],
        retentionDays: 7,
        next: null,
        ...overrides,
    }
}

function ownerSession(role = 'owner') {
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

function holdsSecret(value) {
    const text = JSON.stringify(value)
    return text.includes(onceSecret) || text.includes(callBody) || text.includes('/api/calls/')
}

test('delivery projections keep v1 fields and drop a body, secret, or address', () => {
    assert.equal(routineIdOf({ routineId: ids.routine }), ids.routine)
    assert.equal(deliveryAfterOf({}), undefined)
    assert.deepEqual(deliveryAfterOf({ after: { receivedAt: '2026-12-21T12:00:00Z', id: ids.delivery } }), {
        receivedAt: '2026-12-21T12:00:00Z',
        id: ids.delivery,
    })
    assert.equal(callsADayOf({ callsADay: 9 }), 9)
    assert.equal(callsADayOf({ callsADay: null }), null)
    const read = readDeliveryPage(
        page({
            deliveries: [
                delivery({
                    callSecret: onceSecret,
                    body: callBody,
                    callPath: '/api/calls/abc123',
                }),
            ],
            next: { receivedAt: '2026-12-21T11:00:00Z', id: ids.older },
        }),
    )
    assert.equal(read.retentionDays, 7)
    assert.equal(read.deliveries[0].outcome, 'started')
    assert.equal(read.next.id, ids.older)
    assert.equal(holdsSecret(read), false)
    assert.equal('callSecret' in read.deliveries[0], false)
    assert.equal('body' in read.deliveries[0], false)
    assert.equal('callPath' in read.deliveries[0], false)
    assert.throws(() => deliveryAfterOf({ after: { receivedAt: '2026-12-21T12:00:00Z' } }), RoutineProblem)
    assert.throws(() => callsADayOf({}), RoutineProblem)
    assert.throws(() => callsADayOf({ callsADay: 0 }), RoutineProblem)
})

test('handlers list deliveries, pause calls, and set the space cap on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/deliveries` && method === 'GET') {
            return {
                status: 200,
                value: page({
                    deliveries: [delivery({ callSecret: onceSecret, body: callBody, callPath: '/api/calls/abc123' })],
                    next: { receivedAt: '2026-12-21T11:00:00Z', id: ids.older },
                }),
            }
        }
        if (
            path ===
                `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/deliveries?before=2026-12-21T11%3A00%3A00Z&beforeId=${ids.older}` &&
            method === 'GET'
        ) {
            return { status: 200, value: page({ deliveries: [delivery({ id: ids.older, outcome: 'filtered', runId: null })] }) }
        }
        if (
            path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/accepting-calls` &&
            method === 'PUT'
        ) {
            assert.equal(body.acceptingCalls, false)
            return { status: 200, value: callRoutine({ acceptingCalls: false, callSecret: onceSecret }) }
        }
        if (path === `/api/spaces/${ids.space}/schedules/call-limit` && method === 'PUT') {
            assert.equal(body.maxCallsPerDay, 9)
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && method === 'GET') {
            return { status: 200, value: [callRoutine()] }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/options` && method === 'GET') {
            return { status: 200, value: { allowCalls: true, maxCallBodyBytes: 16384, maxCallsPerHour: 30, callsADayCap: 100 } }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}` && method === 'PUT') {
            assert.equal(body.maxCallsPerDay, 10)
            return { status: 200, value: callRoutine({ maxCallsPerDay: 10, callsADayCap: 10 }) }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const first = await handleBotRoutines(http, 'routineDeliveries', { bot: ids.bot, routineId: ids.routine })
    assert.equal(first.deliveries[0].id, ids.delivery)
    assert.equal(holdsSecret(first), false)
    const next = await handleBotRoutines(http, 'routineDeliveries', {
        bot: ids.bot,
        routineId: ids.routine,
        after: first.next,
    })
    assert.equal(next.deliveries[0].outcome, 'filtered')
    const paused = await handleBotRoutines(http, 'setRoutineAcceptingCalls', {
        bot: ids.bot,
        routineId: ids.routine,
        acceptingCalls: false,
        confirmed: true,
    })
    assert.equal(paused.acceptingCalls, false)
    assert.equal('callSecret' in paused, false)
    assert.equal(
        await handleBotRoutines(http, 'setRoutineCallLimit', { callsADay: 9, confirmed: true }),
        undefined,
    )
    const capped = await handleBotRoutines(http, 'updateRoutine', {
        bot: ids.bot,
        routineId: ids.routine,
        prompt: 'Handle the inbound event.',
        trigger: 'call',
        enabled: true,
        maxCallsPerDay: 10,
    })
    assert.equal(capped.maxCallsPerDay, 10)
    assert.equal(capped.callsADayCap, 10)
})

test('writes need confirmation and an incomplete cursor never reaches the network', async () => {
    const http = client(() => {
        throw new Error('network')
    })
    await assert.rejects(
        handleBotRoutines(http, 'setRoutineAcceptingCalls', {
            bot: ids.bot,
            routineId: ids.routine,
            acceptingCalls: false,
        }),
        (error) => error instanceof RoutineProblem && /Confirm/.test(error.message),
    )
    await assert.rejects(
        handleBotRoutines(http, 'setRoutineCallLimit', { callsADay: 9 }),
        (error) => error instanceof RoutineProblem && /Confirm/.test(error.message),
    )
    await assert.rejects(
        handleBotRoutines(http, 'routineDeliveries', {
            bot: ids.bot,
            routineId: ids.routine,
            after: { receivedAt: '2026-12-21T12:00:00Z' },
        }),
        (error) => error instanceof RoutineProblem,
    )
    assert.equal(http.calls.length, 0)
})

test('the transport maps delivery, pause, and cap actions through the chosen space', async () => {
    for (const action of ['routineDeliveries', 'setRoutineAcceptingCalls', 'setRoutineCallLimit']) {
        assert.ok(botRoutineActions.includes(action))
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const parsed = new URL(url)
        seen.push(`${init.method} ${parsed.pathname}${parsed.search}`)
        if (parsed.pathname === '/api/antiforgery') return Response.json({})
        if (parsed.pathname === '/api/sign-in') return Response.json(ownerSession())
        if (
            parsed.pathname === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/deliveries` &&
            init.method === 'GET'
        ) {
            return Response.json(page({ deliveries: [delivery({ callSecret: onceSecret, body: callBody })] }))
        }
        if (
            parsed.pathname === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/accepting-calls` &&
            init.method === 'PUT'
        ) {
            return Response.json(callRoutine({ acceptingCalls: JSON.parse(init.body).acceptingCalls }))
        }
        if (parsed.pathname === `/api/spaces/${ids.space}/schedules/call-limit` && init.method === 'PUT') {
            assert.deepEqual(JSON.parse(init.body), { maxCallsPerDay: null })
            return new Response(null, { status: 204 })
        }
        throw new Error(`unexpected ${init.method} ${parsed.pathname}`)
    })
    const listed = await request('routineDeliveries', { ...scope, bot: ids.bot, routineId: ids.routine })
    assert.equal(listed.deliveries[0].deliveryId, 'delivery-1')
    assert.equal(holdsSecret(listed), false)
    const resumed = await request('setRoutineAcceptingCalls', {
        ...scope,
        bot: ids.bot,
        routineId: ids.routine,
        acceptingCalls: true,
        confirmed: true,
    })
    assert.equal(resumed.acceptingCalls, true)
    assert.equal(
        await request('setRoutineCallLimit', { ...scope, callsADay: null, confirmed: true }),
        undefined,
    )
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('member 404 stays 404 and a delivery write is not retried', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path.includes('/deliveries') || path.endsWith('/accepting-calls') || path.endsWith('/call-limit')) {
            writes.push(`${init.method} ${path}`)
            return problem(404, 'Not Found')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        request('routineDeliveries', { ...scope, routineId: ids.routine }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    await assert.rejects(
        request('setRoutineAcceptingCalls', {
            ...scope,
            routineId: ids.routine,
            acceptingCalls: false,
            confirmed: true,
        }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    await assert.rejects(
        request('setRoutineCallLimit', { account: scope.account, space: scope.space, callsADay: 9, confirmed: true }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    assert.equal(writes.length, 3)

    const attempts = []
    const retrying = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path.endsWith('/accepting-calls') && init.method === 'PUT') {
            attempts.push(path)
            return problem(500, 'The routine could not be saved.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        retrying('setRoutineAcceptingCalls', {
            ...scope,
            routineId: ids.routine,
            acceptingCalls: true,
            confirmed: true,
        }),
        (error) => error instanceof ApiError && error.status === 500,
    )
    assert.equal(attempts.length, 1)
})

test('tenant switching keeps delivery reads and cap writes inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/deliveries`) {
            await held
            return Response.json(page())
        }
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/schedules` && init.method === 'GET') {
            return Response.json([callRoutine({ prompt: 'Other space routine.' })])
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        request('routineDeliveries', { ...scope, space: 'outside', bot: ids.bot, routineId: ids.routine }),
        /another space/,
    )
    const pending = request('routineDeliveries', { ...scope, bot: ids.bot, routineId: ids.routine })
    await assert.rejects(
        request('setRoutineCallLimit', { ...other, callsADay: 4, confirmed: true }),
        /another space/,
    )
    const switched = request('routines', { ...other, bot: ids.bot })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed[0].prompt, 'Other space routine.')
})
