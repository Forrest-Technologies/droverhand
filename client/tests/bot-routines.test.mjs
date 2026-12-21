import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    RoutineProblem,
    botIdOf,
    checkOf,
    disableWrite,
    readCheck,
    readOptions,
    readPage,
    readRoutine,
    readRoutines,
    readRunOnce,
    readTimeZones,
    refuseCalls,
    revealOf,
    routineIdOf,
    withoutSecret,
    writeOf,
} from '../src/botRoutines.ts'
import { botRoutineActions, handleBotRoutines } from '../src/botRoutinesHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    routine: '21212121-2121-4121-8121-212121212121',
    callRoutine: '23232323-2323-4232-8232-232323232323',
    owner: '31313131-3131-4131-8131-313131313131',
    thread: '41414141-4141-4141-8141-414141414141',
    run: '51515151-5151-4151-8151-515151515151',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

const onceSecret = 'call-secret-shown-once-never-again'

function timeRoutine(overrides = {}) {
    return {
        id: ids.routine,
        botId: ids.bot,
        ownerUserId: ids.owner,
        cron: '0 8 * * 1-5',
        timeZone: 'Europe/Berlin',
        prompt: 'Review overnight mail.',
        threadMode: 'same_thread',
        enabled: true,
        nextRunAt: '2026-12-21T07:00:00Z',
        trigger: 'time',
        lastRunAt: '2026-12-18T07:00:00Z',
        lastOutcome: 'completed',
        lastRunId: ids.run,
        lastThreadId: ids.thread,
        ...overrides,
    }
}

function callRoutine(overrides = {}) {
    return {
        id: ids.callRoutine,
        botId: ids.bot,
        ownerUserId: ids.owner,
        cron: '',
        timeZone: '',
        prompt: 'Handle the inbound event.',
        threadMode: 'same_thread',
        enabled: false,
        nextRunAt: null,
        trigger: 'call',
        callPath: '/api/calls/abc123',
        acceptingCalls: true,
        callsToday: 0,
        callsRefusedToday: 0,
        ...overrides,
    }
}

function options(overrides = {}) {
    return { allowCalls: true, maxCallBodyBytes: 16384, maxCallsPerHour: 30, callsADayCap: 100, ...overrides }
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
    return JSON.stringify(value).includes(onceSecret)
}

test('routine projections keep editor fields and drop a listed secret', () => {
    assert.equal(botIdOf({ bot: ids.bot }), ids.bot)
    assert.equal(routineIdOf({ routine: ids.routine }), ids.routine)
    const listed = readRoutines([timeRoutine({ threadMode: 'new_thread', callSecret: onceSecret })])
    assert.equal(listed[0].threadMode, 'same_thread')
    assert.equal(listed[0].prompt, 'Review overnight mail.')
    assert.equal('callSecret' in withoutSecret(listed[0]), false)
    const revealed = readRoutine(callRoutine({ callSecret: onceSecret }), true)
    assert.equal(revealed.callSecret, onceSecret)
    assert.deepEqual(revealOf(revealed, 'https://example.com'), {
        address: 'https://example.com/api/calls/abc123',
        secret: onceSecret,
    })
    assert.equal('callSecret' in readRoutine(callRoutine({ callSecret: onceSecret }), false), false)
    assert.deepEqual(readOptions(options()), options())
    assert.deepEqual(readCheck({ problem: null, next: ['2026-12-21T07:00:00Z'] }), {
        problem: null,
        next: ['2026-12-21T07:00:00Z'],
    })
    assert.deepEqual(readRunOnce({ threadId: ids.thread, runId: ids.run }), { threadId: ids.thread, runId: ids.run })
    assert.deepEqual(readTimeZones([{ id: 'Europe/Berlin', offsetMinutes: 60 }]), [
        { id: 'Europe/Berlin', offsetMinutes: 60 },
    ])
    assert.equal(readPage({ schedules: [timeRoutine()], next: ids.routine }).next, ids.routine)
    assert.throws(() => refuseCalls(options({ allowCalls: false }), 'call'), (error) => error instanceof RoutineProblem)
    assert.throws(() => writeOf({ prompt: '' }), /Write what to ask/)
    assert.equal(writeOf({ prompt: 'Review overnight mail.', cron: '0 8 * * 1-5', timeZone: 'Europe/Berlin' }).enabled, false)
    assert.deepEqual(disableWrite(readRoutine(callRoutine(), false)), {
        cron: null,
        timeZone: null,
        prompt: 'Handle the inbound event.',
        threadMode: 'same_thread',
        enabled: false,
        trigger: 'call',
    })
    assert.deepEqual(checkOf({ cron: '0 8 * * 1-5', timeZone: ' Europe/Berlin ' }), {
        cron: '0 8 * * 1-5',
        timeZone: 'Europe/Berlin',
        scheduleId: null,
        enabled: false,
    })
})

test('handlers list, create, edit, disable, remove, and run routines on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && method === 'GET') {
            return { status: 200, value: [timeRoutine({ callSecret: onceSecret }), callRoutine()] }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/options` && method === 'GET') {
            return { status: 200, value: options() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && method === 'POST') {
            assert.equal(body.enabled, false)
            assert.equal(body.trigger, 'time')
            return { status: 201, value: timeRoutine({ enabled: false }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}` && method === 'PUT') {
            return { status: 200, value: timeRoutine({ prompt: body.prompt, enabled: body.enabled }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}` && method === 'DELETE') {
            return { status: 204, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}/run-once` && method === 'POST') {
            return { status: 202, value: { threadId: ids.thread, runId: ids.run } }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/check` && method === 'POST') {
            assert.equal(body.enabled, false)
            return { status: 200, value: { problem: null, next: ['2026-12-21T07:00:00Z'] } }
        }
        if (path === '/api/time-zones' && method === 'GET') {
            return { status: 200, value: [{ id: 'Europe/Berlin', offsetMinutes: 60 }] }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleBotRoutines(http, 'routines', { bot: ids.bot })
    assert.equal(listed.length, 2)
    assert.equal('callSecret' in listed[0], false)
    const created = await handleBotRoutines(http, 'createRoutine', {
        bot: ids.bot,
        prompt: 'Review overnight mail.',
        cron: '0 8 * * 1-5',
        timeZone: 'Europe/Berlin',
    })
    assert.equal(created.enabled, false)
    const edited = await handleBotRoutines(http, 'updateRoutine', {
        bot: ids.bot,
        routine: ids.routine,
        prompt: 'Review the overnight mail.',
    })
    assert.equal(edited.prompt, 'Review the overnight mail.')
    const disabled = await handleBotRoutines(http, 'disableRoutine', { bot: ids.bot, routine: ids.routine })
    assert.equal(disabled.enabled, false)
    assert.equal(await handleBotRoutines(http, 'removeRoutine', { bot: ids.bot, routine: ids.routine }), undefined)
    const ran = await handleBotRoutines(http, 'runRoutine', { bot: ids.bot, routine: ids.routine })
    assert.equal(ran.threadId, ids.thread)
    const checked = await handleBotRoutines(http, 'checkRoutine', {
        bot: ids.bot,
        cron: '0 8 * * 1-5',
        timeZone: 'Europe/Berlin',
    })
    assert.equal(checked.next[0], '2026-12-21T07:00:00Z')
    const zones = await handleBotRoutines(http, 'timeZones', {})
    assert.equal(zones[0].id, 'Europe/Berlin')
})

test('call routines reveal a secret once and keep it out of later reads and errors', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/options`) {
            return { status: 200, value: options() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && method === 'POST') {
            assert.equal(body.trigger, 'call')
            assert.equal(body.cron, null)
            return { status: 201, value: callRoutine({ callSecret: onceSecret }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && method === 'GET') {
            return { status: 200, value: [callRoutine({ callSecret: onceSecret })] }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.callRoutine}/call-secret`) {
            return { status: 200, value: callRoutine({ callSecret: onceSecret }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.callRoutine}` && method === 'PUT') {
            assert.equal(body.trigger, 'call')
            assert.equal('callAuth' in body, false)
            return { status: 200, value: callRoutine({ enabled: body.enabled, callSecret: onceSecret }) }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const created = await handleBotRoutines(http, 'createRoutine', {
        bot: ids.bot,
        prompt: 'Handle the inbound event.',
        trigger: 'call',
    })
    assert.equal(created.callSecret, onceSecret)
    const listed = await handleBotRoutines(http, 'routines', { bot: ids.bot })
    assert.equal('callSecret' in listed[0], false)
    assert.equal(holdsSecret(listed), false)
    const replaced = await handleBotRoutines(http, 'replaceRoutineSecret', { bot: ids.bot, routine: ids.callRoutine })
    assert.equal(replaced.callSecret, onceSecret)
    const disabled = await handleBotRoutines(http, 'disableRoutine', { bot: ids.bot, routine: ids.callRoutine })
    assert.equal(disabled.enabled, false)
    assert.equal('callSecret' in disabled, false)
    const failing = client(async () => ({ status: 500, value: { title: 'Could not save.', callSecret: onceSecret } }))
    await assert.rejects(
        handleBotRoutines(failing, 'createRoutine', { bot: ids.bot, prompt: 'Handle the inbound event.', trigger: 'call' }),
        (error) => {
            assert.equal(error instanceof ApiError, true)
            assert.equal(holdsSecret({ message: error.message, refusal: error.refusal }), false)
            return true
        },
    )
})

test('the transport maps routine actions through the chosen space', async () => {
    for (const action of botRoutineActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && init.method === 'GET') {
            return Response.json([timeRoutine(), callRoutine()])
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && init.method === 'POST') {
            return Response.json(callRoutine({ callSecret: onceSecret }), { status: 201 })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/options`) return Response.json(options())
        if (path === `/api/spaces/${ids.space}/schedules/mine` && init.method === 'GET') {
            return Response.json([timeRoutine({ callPath: null, callSecret: onceSecret })])
        }
        if (path === `/api/spaces/${ids.space}/schedules/mine/${ids.routine}/turn-off` && init.method === 'POST') {
            return Response.json(timeRoutine({ enabled: false }))
        }
        if (path === `/api/spaces/${ids.space}/schedules/page` && init.method === 'GET') {
            return Response.json({ schedules: [timeRoutine()], next: null })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('routines', { ...scope, bot: ids.bot })
    assert.equal(listed[1].trigger, 'call')
    const created = await request('createRoutine', {
        ...scope,
        bot: ids.bot,
        prompt: 'Handle the inbound event.',
        trigger: 'call',
    })
    assert.equal(created.callSecret, onceSecret)
    const mine = await request('myRoutines', scope)
    assert.equal('callSecret' in mine[0], false)
    const off = await request('turnOffMyRoutine', { ...scope, routine: ids.routine })
    assert.equal(off.enabled, false)
    const space = await request('spaceRoutines', scope)
    assert.equal(space.schedules[0].id, ids.routine)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('the transport maps the editor disabled time routine and zone update', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const bodies = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && init.method === 'POST') {
            bodies.push(JSON.parse(init.body))
            return Response.json(timeRoutine({ enabled: false, nextRunAt: null, timeZone: 'UTC', cron: '0 8 * * 1-5' }), {
                status: 201,
            })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && init.method === 'GET') {
            return Response.json([timeRoutine({ enabled: false, nextRunAt: null, timeZone: 'UTC', cron: '0 8 * * 1-5' })])
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/${ids.routine}` && init.method === 'PUT') {
            bodies.push(JSON.parse(init.body))
            return Response.json(
                timeRoutine({
                    enabled: false,
                    nextRunAt: null,
                    prompt: JSON.parse(init.body).prompt,
                    cron: JSON.parse(init.body).cron,
                    timeZone: JSON.parse(init.body).timeZone,
                }),
            )
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/check` && init.method === 'POST') {
            bodies.push(JSON.parse(init.body))
            return Response.json({ problem: null, next: ['2026-12-21T07:00:00Z'] })
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const created = await request('createRoutine', {
        ...scope,
        prompt: 'Review overnight mail.',
        threadMode: 'same_thread',
        enabled: false,
        trigger: 'time',
        cron: '0 8 * * 1-5',
        timeZone: 'UTC',
    })
    assert.equal(created.enabled, false)
    assert.equal(created.nextRunAt, null)
    const listed = await request('routines', scope)
    const updated = await request('updateRoutine', {
        ...scope,
        routine: ids.routine,
        reviewed: listed[0],
        prompt: 'Review overnight mail.',
        threadMode: 'same_thread',
        enabled: false,
        trigger: 'time',
        cron: '30 9 * * 1-5',
        timeZone: 'Europe/Berlin',
    })
    assert.equal(updated.timeZone, 'Europe/Berlin')
    assert.equal(updated.enabled, false)
    const checked = await request('checkRoutine', {
        ...scope,
        cron: '30 9 * * 1-5',
        timeZone: 'Europe/Berlin',
        enabled: false,
        routine: ids.routine,
    })
    assert.equal(checked.next[0], '2026-12-21T07:00:00Z')
    assert.equal(bodies[0].enabled, false)
    assert.equal(bodies[0].trigger, 'time')
    assert.equal(bodies[0].timeZone, 'UTC')
    assert.equal(bodies[1].timeZone, 'Europe/Berlin')
    assert.equal(bodies[1].cron, '30 9 * * 1-5')
    assert.equal(bodies[1].enabled, false)
    assert.equal(bodies[2].scheduleId, ids.routine)
    assert.equal(bodies[2].enabled, false)
})

test('member 404 stays 404 and a side-effect write is not retried', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/schedules/mine`) return Response.json([timeRoutine({ enabled: true })])
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules`) {
            if (init.method !== 'GET') writes.push(`${init.method} ${path}`)
            return problem(404, 'Not Found')
        }
        if (path.endsWith('/run-once') || path.endsWith('/call-secret') || path.includes(`/bots/${ids.bot}/schedules/`)) {
            writes.push(`${init.method} ${path}`)
            return problem(404, 'Not Found')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('routines', scope), (error) => error instanceof ApiError && error.status === 404)
    await assert.rejects(
        request('createRoutine', { ...scope, prompt: 'Review overnight mail.', cron: '0 8 * * 1-5', timeZone: 'UTC' }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    await assert.rejects(
        request('runRoutine', { ...scope, routine: ids.routine }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    const mine = await request('myRoutines', { account: scope.account, space: scope.space })
    assert.equal(mine[0].id, ids.routine)
    assert.equal(writes.filter((entry) => entry.startsWith('POST')).length, 2)

    const attempts = []
    const retrying = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules` && init.method === 'POST') {
            attempts.push(path)
            return problem(500, 'The routine could not be saved.')
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(
        retrying('createRoutine', {
            ...scope,
            prompt: 'Review overnight mail.',
            cron: '0 8 * * 1-5',
            timeZone: 'UTC',
        }),
        (error) => error instanceof ApiError && error.status === 500,
    )
    assert.equal(attempts.length, 1)
})

test('tenant switching keeps routines inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules`) {
            await held
            return Response.json([timeRoutine()])
        }
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/schedules`) {
            return Response.json([timeRoutine({ prompt: 'Other space routine.' })])
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('routines', { ...scope, space: 'outside', bot: ids.bot }), /another space/)
    await assert.rejects(request('routines', { ...scope, bot: 'not-a-bot' }), /bot of this space/)
    const pending = request('routines', { ...scope, bot: ids.bot })
    const switched = request('routines', { ...other, bot: ids.bot })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed[0].prompt, 'Other space routine.')
    for (const action of ['myRoutines', 'turnOffMyRoutine', 'spaceRoutines']) {
        await assert.rejects(request(action, { ...scope, routine: ids.routine }), /another space/)
    }
})

test('space routine pages fall back to the older list route', async () => {
    const http = client(async ({ method, path }) => {
        if (path === `/api/spaces/${ids.space}/schedules/page` && method === 'GET') {
            return { status: 404, value: undefined }
        }
        if (path === `/api/spaces/${ids.space}/schedules` && method === 'GET') {
            return { status: 200, value: [timeRoutine({ callSecret: onceSecret })] }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const page = await handleBotRoutines(http, 'spaceRoutines', {})
    assert.equal(page.next, null)
    assert.equal(page.schedules[0].id, ids.routine)
    assert.equal('callSecret' in page.schedules[0], false)
})

test('call routines stay refused when the server has turned calls off', async () => {
    const posts = []
    const http = client(async ({ method, path }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/schedules/options`) {
            return { status: 200, value: options({ allowCalls: false }) }
        }
        if (method === 'POST') posts.push(path)
        throw new Error(`unexpected ${method} ${path}`)
    })
    await assert.rejects(
        handleBotRoutines(http, 'createRoutine', { bot: ids.bot, prompt: 'Handle the inbound event.', trigger: 'call' }),
        (error) => error instanceof RoutineProblem && /turned off/.test(error.message),
    )
    assert.equal(posts.length, 0)
})

test('disable and resume refuse to change a schedule edited elsewhere', async () => {
    const http = client(() => ({ status: 200, value: [timeRoutine()] }))
    const reviewed = readRoutine(timeRoutine({ prompt: 'Earlier prompt' }), false)
    for (const action of ['disableRoutine', 'updateRoutine']) {
        await assert.rejects(handleBotRoutines(http, action, {
            bot: ids.bot, routine: ids.routine, enabled: true, reviewed,
        }), /routine changed/)
    }
    assert.deepEqual(http.calls.map(call => call.method), ['GET', 'GET'])
})
