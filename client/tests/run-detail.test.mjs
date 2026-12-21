import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    RunDetailProblem,
    activityQuery,
    decisionOf,
    readActivity,
    readRunPage,
    readRunSummary,
    readRunUsage,
    readWaitingPage,
    runsQuery,
    waitingQuery,
} from '../src/runDetail.ts'
import { handleRunDetail, runDetailActions } from '../src/runDetailHandlers.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    thread: '11111111-1111-4111-8111-111111111111',
    bot: '22222222-2222-4222-8222-222222222222',
    childBot: '23232323-2323-4232-8232-232323232323',
    run: '33333333-3333-4333-8333-333333333333',
    childRun: '34343434-3434-4343-8343-343434343434',
    call: '44444444-4444-4444-8444-444444444444',
    childCall: '45454545-4545-4454-8454-454545454545',
    otherCall: '46464646-4646-4464-8464-464646464646',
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

function summary(overrides = {}) {
    return {
        id: ids.run,
        threadId: ids.thread,
        botId: ids.bot,
        rootRunId: ids.run,
        status: 'waiting',
        statusReason: 'awaiting_approval',
        error: null,
        attempt: 1,
        lastEventSeq: 12,
        usage: { input: 10, output: 4, cached: 0, cost: 0.01 },
        startedAt: '2026-12-18T15:00:00.000Z',
        finishedAt: null,
        ...overrides,
    }
}

function runRow(overrides = {}) {
    return {
        id: ids.run,
        threadId: ids.thread,
        botId: ids.bot,
        botName: 'Scout',
        status: 'waiting',
        statusReason: 'awaiting_approval',
        error: null,
        started: 'message',
        scheduleId: null,
        asked: 'Look this up',
        startedAt: '2026-12-18T15:00:00.000Z',
        finishedAt: null,
        waitingForCaller: true,
        ...overrides,
    }
}

function waitingCall(overrides = {}) {
    return {
        id: ids.call,
        runId: ids.run,
        rootRunId: ids.run,
        threadId: ids.thread,
        botId: ids.bot,
        botName: 'Scout',
        toolName: 'web.search',
        toolTitle: 'Search the web',
        arguments: '{"q":"ridge"}',
        kind: 'approval',
        since: '2026-12-18T15:01:00.000Z',
        ...overrides,
    }
}

function usage(overrides = {}) {
    return {
        runId: ids.run,
        currency: 'USD',
        own: {
            cost: 0.12,
            inputTokens: 20,
            outputTokens: 8,
            cachedTokens: 2,
            leavesOutUnpriced: false,
            uncountedCurrencies: null,
        },
        tree: null,
        modelOutputRate: 12.5,
        ...overrides,
    }
}

function event(seq, runId, type, data) {
    return { seq, runId, type, data: JSON.stringify(data), createdAt: '2026-12-18T15:00:00.000Z' }
}

function toolEvents() {
    return [
        event(1, ids.run, 'run.started', { status: 'running' }),
        event(2, ids.run, 'tool.requested', {
            toolCallId: ids.call,
            toolName: 'delegate',
            title: 'Hand work to a bot',
            arguments: '{"task":"Find sources"}',
            effect: 'allow',
        }),
        event(3, ids.run, 'tool.started', { toolCallId: ids.call }),
        event(4, ids.run, 'delegation.started', {
            toolCallId: ids.call,
            childRunId: ids.childRun,
            childBotId: ids.childBot,
        }),
        event(5, ids.childRun, 'run.started', { status: 'running' }),
        event(6, ids.childRun, 'tool.requested', {
            toolCallId: ids.childCall,
            toolName: 'web.search',
            title: 'Search the web',
            arguments: '{"q":"ridge"}',
            effect: 'ask',
        }),
        event(7, ids.childRun, 'tool.approval_requested', { toolCallId: ids.childCall, requestId: 'r1', callId: 'c1' }),
        event(8, ids.childRun, 'tool.approved', { toolCallId: ids.childCall, decidedByUserId: ids.bot }),
        event(9, ids.childRun, 'tool.started', { toolCallId: ids.childCall }),
        event(10, ids.childRun, 'tool.output', { toolCallId: ids.childCall, stream: 'stdout', text: 'found ' }),
        event(11, ids.childRun, 'tool.output', { toolCallId: ids.childCall, stream: 'stdout', text: 'two' }),
        event(12, ids.childRun, 'tool.completed', {
            toolCallId: ids.childCall,
            outcome: 'completed',
            isError: false,
            preview: 'Two sources.',
            durationMs: 40,
        }),
        event(13, ids.childRun, 'run.completed', { status: 'completed' }),
        event(14, ids.run, 'delegation.completed', {
            toolCallId: ids.call,
            childRunId: ids.childRun,
            childBotId: ids.childBot,
            outcome: 'completed',
            summary: 'Two sources.',
        }),
        event(15, ids.run, 'tool.completed', {
            toolCallId: ids.call,
            outcome: 'completed',
            isError: false,
            preview: 'Two sources.',
            durationMs: 90,
        }),
        event(16, ids.run, 'run.completed', { status: 'completed' }),
        event(12, ids.childRun, 'tool.completed', {
            toolCallId: ids.childCall,
            outcome: 'failed',
            isError: true,
            preview: 'replay',
            durationMs: 1,
        }),
    ]
}

test('waiting, run, usage, and activity projections keep the screen shapes', () => {
    const waiting = readWaitingPage({ calls: [waitingCall(), waitingCall({ id: ids.otherCall, kind: 'takeover', toolTitle: null })], next: 'cursor-1' })
    assert.equal(waiting.calls[0].toolTitle, 'Search the web')
    assert.equal(waiting.calls[0].kind, 'approval')
    assert.equal(waiting.calls[1].kind, 'takeover')
    assert.equal('toolTitle' in waiting.calls[1], false)
    assert.equal(waiting.next, 'cursor-1')

    const page = readRunPage({ runs: [runRow()], next: ids.run })
    assert.equal(page.runs[0].waitingForCaller, true)
    assert.equal(page.runs[0].asked, 'Look this up')
    assert.equal(page.next, ids.run)
    assert.equal('scheduleId' in page.runs[0], false)

    const run = readRunSummary(summary({ attempt: '2', error: { kind: 'unknown', message: 'The run failed.' }, status: 'failed' }))
    assert.equal(run.attempt, 2)
    assert.equal(run.rootRunId, ids.run)
    assert.equal(run.error.message, 'The run failed.')
    assert.equal('usage' in run, false)
    assert.equal('lastEventSeq' in run, false)

    const meter = readRunUsage(usage({ own: { ...usage().own, cost: null, inputTokens: '20' }, tree: usage().own }))
    assert.equal(meter.own.cost, null)
    assert.equal(meter.own.inputTokens, 20)
    assert.equal(meter.tree.outputTokens, 8)
    assert.equal(meter.modelOutputRate, 12.5)
    assert.equal('runId' in meter, false)

    const tools = readActivity(toolEvents(), ids.run)
    assert.equal(tools.length, 2)
    assert.equal(tools[0].toolCallId, ids.call)
    assert.equal(tools[0].depth, 0)
    assert.equal(tools[0].outcome, 'completed')
    assert.equal(tools[1].toolCallId, ids.childCall)
    assert.equal(tools[1].depth, 1)
    assert.equal(tools[1].approvedByPerson, true)
    assert.equal(tools[1].output, 'found two')
    assert.equal(tools[1].preview, 'Two sources.')
    assert.equal(tools[1].state, 'completed')
})

test('query mapping keeps Chat and Runs filters on the v1 names', () => {
    assert.equal(waitingQuery({}), '')
    assert.equal(waitingQuery({ after: 'cursor-1' }), '?after=cursor-1')
    assert.equal(runsQuery({ waiting: true }), '?waitingForMe=true')
    assert.equal(runsQuery({ outcome: 'failed', after: ids.run }), `?after=${ids.run}&outcome=failed`)
    assert.equal(activityQuery({ run: ids.run }), `?runs=${ids.run}`)
    assert.deepEqual(decisionOf({ approve: false, thread: ids.thread, run: ids.run, call: ids.call }), { approved: false })
    assert.deepEqual(decisionOf({ approve: true, approveFor15Minutes: true }), { approved: true, approveFor15Minutes: true })
    assert.deepEqual(decisionOf({ approve: false, approveFor15Minutes: true }), { approved: false })
    assert.throws(() => decisionOf({ call: ids.call }), (error) => error instanceof RunDetailProblem)
    assert.throws(() => runsQuery({ after: 'nope' }), /cursor/)
})

test('an open call on a finished run is settled, and a replayed event does not change it twice', () => {
    const tools = readActivity(
        [
            event(1, ids.run, 'tool.requested', {
                toolCallId: ids.call,
                toolName: 'web.search',
                title: 'Search the web',
                arguments: '{}',
                effect: 'ask',
            }),
            event(2, ids.run, 'tool.approval_requested', { toolCallId: ids.call }),
            event(3, ids.run, 'run.cancelled', { status: 'cancelled' }),
            event(2, ids.run, 'tool.approved', { toolCallId: ids.call }),
        ],
        ids.run,
    )
    assert.equal(tools[0].state, 'cancelled')
    assert.equal(tools[0].approvedByPerson, false)
})

test('Chat and Runs answer shapes post a decision in the chosen space', async () => {
    for (const action of runDetailActions) assert.ok(implementedActions.includes(action))
    const scope = { account: 'owner@example.com', space: ids.space }
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname + new URL(url).search
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/runs/waiting`) {
            return Response.json({ calls: [waitingCall()], next: null })
        }
        if (path === `/api/spaces/${ids.space}/runs?waitingForMe=true`) {
            return Response.json({ runs: [runRow()], next: null })
        }
        if (path === `/api/spaces/${ids.space}/runs?outcome=failed`) {
            return Response.json({ runs: [runRow({ status: 'failed', waitingForCaller: false, asked: null })], next: null })
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}`) return Response.json(summary())
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}/usage`) return Response.json(usage())
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/tool-events?runs=${ids.run}`) {
            return Response.json(toolEvents())
        }
        if (path === `/api/spaces/${ids.space}/tool-calls/${ids.call}/decision` && init.method === 'POST') {
            writes.push(JSON.parse(init.body))
            return Response.json(summary({ status: 'running', statusReason: null }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })

    const waiting = await request('waiting', scope)
    assert.equal(waiting.calls[0].id, ids.call)
    const listed = await request('runs', { ...scope, waiting: true })
    assert.equal(listed.runs[0].botName, 'Scout')
    const failed = await request('runs', { ...scope, outcome: 'failed' })
    assert.equal(failed.runs[0].status, 'failed')
    const run = await request('run', { ...scope, run: ids.run })
    assert.equal(run.threadId, ids.thread)
    const meter = await request('usage', { ...scope, run: ids.run })
    assert.equal(meter.currency, 'USD')
    const activity = await request('activity', { ...scope, thread: ids.thread, run: ids.run })
    assert.equal(activity[1].depth, 1)

    const chat = await request('answer', { ...scope, thread: ids.thread, run: ids.run, call: ids.call, approve: true })
    assert.equal(chat.status, 'running')
    const journal = await request('answer', { ...scope, run: ids.run, call: ids.call, approve: false })
    assert.equal(journal.id, ids.run)
    assert.deepEqual(writes, [{ approved: true }, { approved: false }])
})

test('authorization, stale decisions, and unreadable answers keep the server status', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession('member'))
        if (path === `/api/spaces/${ids.space}/tool-calls/${ids.call}/decision`) {
            return problem(403, 'Only the run’s person or a space admin may answer this call.')
        }
        if (path === `/api/spaces/${ids.space}/tool-calls/${ids.otherCall}/decision`) {
            return problem(409, 'This call is no longer waiting for an answer.')
        }
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}`) return problem(404, 'Not found.')
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/tool-events`) return problem(404, 'Not found.')
        if (path === `/api/spaces/${ids.space}/runs/waiting`) return Response.json({ nope: true })
        throw new Error(`unexpected ${init.method} ${path}`)
    })

    await assert.rejects(request('answer', { ...scope, thread: ids.thread, run: ids.run, call: ids.call, approve: true }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 403)
        assert.match(error.message, /space admin/)
        return true
    })
    await assert.rejects(request('answer', { ...scope, run: ids.run, call: ids.otherCall, approve: false }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 409)
        assert.match(error.message, /no longer waiting/)
        return true
    })
    await assert.rejects(request('run', { ...scope, run: ids.run }), (error) => error instanceof ApiError && error.status === 404)
    await assert.rejects(
        request('activity', { ...scope, thread: ids.thread, run: ids.run }),
        (error) => error instanceof ApiError && error.status === 404,
    )
    await assert.rejects(request('waiting', scope), (error) => error instanceof RunDetailProblem)
    await assert.rejects(request('answer', { ...scope, approve: true }), /tool call/)
    await assert.rejects(request('run', { ...scope, run: 'not-a-run' }), /Choose a run first/)
})

test('tenant switching keeps run detail inside the chosen space', async () => {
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
        if (path === `/api/spaces/${ids.space}/runs/waiting`) {
            await held
            return Response.json({ calls: [waitingCall()], next: null })
        }
        if (path === `/api/spaces/${ids.otherSpace}/runs/waiting`) {
            return Response.json({
                calls: [waitingCall({ botName: 'Other scout', arguments: '{"q":"other"}' })],
                next: null,
            })
        }
        if (path === `/api/spaces/${ids.space}/tool-calls/${ids.call}/decision`) {
            await held
            return Response.json(summary({ status: 'running' }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })

    await assert.rejects(request('waiting', { ...scope, space: 'outside' }), /another space/)
    const pending = request('waiting', scope)
    const switched = request('waiting', other)
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.calls[0].botName, 'Other scout')
    assert.equal(listed.calls[0].arguments, '{"q":"other"}')
    assert.equal(seen.includes(`GET /api/spaces/${ids.otherSpace}/runs/waiting`), true)
})

test('a scoped handler never talks to another space path', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            if (path.endsWith('/runs/waiting')) return { status: 200, value: { calls: [], next: null } }
            throw new Error(`unexpected ${method} ${path}`)
        },
    }
    const page = await handleRunDetail(http, 'waiting', {})
    assert.deepEqual(page, { calls: [] })
    assert.deepEqual(calls, [{ method: 'GET', path: `/api/spaces/${ids.space}/runs/waiting`, body: undefined }])
})
