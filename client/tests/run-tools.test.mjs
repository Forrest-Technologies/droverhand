import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { readActivity } from '../src/runDetail.ts'
import {
    latestLine,
    runActive,
    runReasonText,
    runStatusName,
    toolDetail,
    toolIsOpen,
    toolOutcomeText,
    toolOutputLabel,
    toolStateName,
} from '../src/runActivity.ts'
import {
    holdWords,
    isSandboxHandover,
    needsSandboxInput,
    screenLive,
    screenRefreshDelay,
} from '../src/screenAccess.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    thread: '11111111-1111-4111-8111-111111111111',
    bot: '22222222-2222-4222-8222-222222222222',
    run: '33333333-3333-4333-8333-333333333333',
    call: '44444444-4444-4444-8444-444444444444',
}
const scope = { account: 'owner@example.com', space: ids.space }

function event(seq, runId, type, data) {
    return { seq, runId, type, data: JSON.stringify(data), createdAt: '2026-12-20T12:00:00.000Z' }
}

function summary(overrides = {}) {
    return {
        id: ids.run,
        threadId: ids.thread,
        botId: ids.bot,
        rootRunId: ids.run,
        status: 'cancelled',
        statusReason: 'cancelled_by_user',
        error: null,
        attempt: 1,
        lastEventSeq: 1,
        startedAt: '2026-12-20T12:00:00.000Z',
        finishedAt: '2026-12-20T12:00:05.000Z',
        ...overrides,
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(routes) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        async fetch(url, init) {
            const { pathname } = new URL(url)
            if (pathname === '/api/antiforgery') return Response.json({})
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
            const route = `${init.method} ${pathname}`
            calls.push({ route, body: init.body === undefined ? undefined : JSON.parse(init.body) })
            const respond = routes[route]
            if (!respond) throw new Error(`unexpected ${route}`)
            return respond()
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

test('tool and run states say what happened, including partial work', () => {
    assert.equal(runStatusName('running'), 'Running')
    assert.equal(runStatusName('cancelled', 'cancelled_by_user'), 'Stopped')
    assert.equal(runStatusName('waiting', 'awaiting_takeover'), 'Waiting for you to take over the screen')
    assert.equal(runStatusName('waiting', 'awaiting_approval'), 'Waiting for an approval')
    assert.equal(runReasonText('awaiting_takeover'), 'A person is needed at the sandbox screen.')
    assert.equal(runReasonText('cancelled_by_parent'), 'Stopped because the run above it stopped.')
    assert.equal(runReasonText('something_new'), undefined)
    for (const status of ['queued', 'running', 'waiting']) assert.equal(runActive(status), true)
    for (const status of ['completed', 'failed', 'cancelled']) assert.equal(runActive(status), false)

    assert.equal(toolStateName({ state: 'requested' }), 'Requested')
    assert.equal(toolStateName({ state: 'awaiting_approval' }), 'Waiting for you')
    assert.equal(toolStateName({ state: 'approved' }), 'Approved')
    assert.equal(toolStateName({ state: 'running' }), 'Running')
    assert.equal(toolStateName({ state: 'completed' }), 'Done')
    assert.equal(toolStateName({ state: 'completed', isError: true }), 'Failed')
    assert.equal(toolStateName({ state: 'failed', isError: true }), 'Failed')
    assert.equal(toolStateName({ state: 'denied' }), 'Denied')
    assert.equal(toolStateName({ state: 'interrupted', isError: true }), 'Interrupted, outcome unknown')
    assert.equal(toolStateName({ state: 'cancelled', isError: true }), 'Stopped')
    assert.equal(toolIsOpen({ state: 'running' }), true)
    assert.equal(toolIsOpen({ state: 'awaiting_approval' }), true)
    assert.equal(toolIsOpen({ state: 'completed' }), false)
    assert.equal(toolIsOpen({ state: 'cancelled' }), false)
})

test('the collapsed tool card shows the newest progress and keeps the full output in the disclosure', () => {
    const running = {
        toolName: 'sandbox.run',
        title: 'Run a command',
        state: 'running',
        output: 'first line\nsecond line\r\n',
        preview: 'old result',
        arguments: '{"command":"long"}',
        effect: 'allow',
        durationMs: 0,
        approvedByPerson: false,
        depth: 0,
    }
    assert.equal(latestLine(running.output), 'second line')
    assert.equal(toolDetail(running), 'second line')
    assert.equal(toolOutputLabel(running), 'Output so far')
    assert.equal(toolOutcomeText(running), undefined)

    const finished = { ...running, state: 'completed', output: '', preview: 'Two sources.', effect: 'ask' }
    assert.equal(toolDetail(finished), 'Two sources.')
    assert.equal(toolOutputLabel(finished), 'Output')

    const pending = { ...finished, state: 'awaiting_approval', preview: '', arguments: '{"q":"ridge"}' }
    assert.equal(toolDetail(pending), '{"q":"ridge"}')

    const argsOnly = { ...pending, effect: 'allow' }
    assert.equal(toolDetail(argsOnly), '{"q":"ridge"}')
    assert.equal(toolDetail({ ...argsOnly, arguments: '', effect: 'allow' }), '')

    const long = `${'a'.repeat(250)}tail`
    const line = latestLine(long, 20)
    assert.equal(line.length, 20)
    assert.equal(line.startsWith('…'), true)
    assert.equal(line.endsWith('tail'), true)
    assert.equal(latestLine('\n\n'), '')
})

test('cancelled and interrupted calls keep the output that already arrived and say the outcome is unknown', () => {
    const tools = readActivity(
        [
            event(1, ids.run, 'run.started', { status: 'running' }),
            event(2, ids.run, 'tool.requested', {
                toolCallId: ids.call,
                toolName: 'sandbox.run',
                title: 'Run a command',
                arguments: '{"command":"make test"}',
                effect: 'allow',
            }),
            event(3, ids.run, 'tool.started', { toolCallId: ids.call }),
            event(4, ids.run, 'tool.output', { toolCallId: ids.call, stream: 'stdout', text: 'step one\n' }),
            event(5, ids.run, 'tool.output', { toolCallId: ids.call, stream: 'stdout', text: 'step two\n' }),
            event(6, ids.run, 'run.cancelled', { status: 'cancelled' }),
        ],
        ids.run,
    )
    assert.equal(tools[0].state, 'cancelled')
    assert.equal(tools[0].output, 'step one\nstep two\n')
    assert.equal(toolDetail(tools[0]), 'step two')
    assert.equal(toolOutputLabel(tools[0]), 'Partial output')
    assert.equal(toolStateName(tools[0]), 'Stopped')
    assert.match(toolOutcomeText(tools[0]), /Output already received is kept/)

    const interrupted = readActivity(
        [
            event(1, ids.run, 'tool.requested', {
                toolCallId: ids.call,
                toolName: 'computer.click',
                title: 'Click on the screen',
                arguments: '{"x":1,"y":2}',
                effect: 'ask',
            }),
            event(2, ids.run, 'tool.started', { toolCallId: ids.call }),
            event(3, ids.run, 'tool.output', { toolCallId: ids.call, stream: 'stdout', text: 'before cut' }),
            event(4, ids.run, 'tool.completed', {
                toolCallId: ids.call,
                outcome: 'interrupted',
                isError: true,
                preview: '',
                durationMs: 3,
            }),
        ],
        ids.run,
    )
    assert.equal(interrupted[0].state, 'interrupted')
    assert.equal(interrupted[0].output, 'before cut')
    assert.equal(toolStateName(interrupted[0]), 'Interrupted, outcome unknown')
    assert.match(toolOutcomeText(interrupted[0]), /Whether the action took effect is unknown/)
    assert.equal(toolOutputLabel(interrupted[0]), 'Partial output')
})

test('stopping a run posts to its cancel route in the chosen space and keeps the server status', async () => {
    assert.ok(implementedActions.includes('stop'))
    const route = `POST /api/spaces/${ids.space}/runs/${ids.run}/cancel`
    const { request, calls } = await signedIn({ [route]: () => Response.json(summary()) })
    const stopped = await request('stop', { ...scope, run: ids.run })
    assert.equal(stopped.status, 'cancelled')
    assert.deepEqual(calls, [{ route, body: undefined }])

    for (const [status, title] of [
        [403, 'Only the run’s person or a space admin may stop this run.'],
        [409, 'This run has already finished.'],
    ]) {
        const failing = await signedIn({ [route]: () => problem(status, title) })
        const error = await refusedWith(failing.request('stop', { ...scope, run: ids.run }))
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, status)
        assert.equal(failing.calls.length, 1)
    }
})

test('sandbox live view and hold helpers stay separate from personal computer controls', () => {
    for (const name of ['computer.handover', 'computer_handover']) assert.equal(isSandboxHandover(name), true)
    for (const name of ['local.handover', 'local.look', 'local.pilot', 'computer.ask_secret', 'computer.screenshot', '']) {
        assert.equal(isSandboxHandover(name), false)
    }
    assert.equal(
        holdWords({ run: ids.run, forYou: true, since: null }),
        'This bot asked you to take over this screen.',
    )
    assert.equal(
        holdWords({ run: ids.run, forYou: false, since: null }),
        'This bot asked another member of this space to take over this screen.',
    )
    assert.equal(screenRefreshDelay(false, 0), 2000)
    assert.equal(screenRefreshDelay(true, 0), 1000)
    assert.equal(screenRefreshDelay(false, 1), 4000)
    assert.equal(screenRefreshDelay(false, 4), 30000)
    assert.equal(screenRefreshDelay(false, 99), 30000)
    assert.equal(screenRefreshDelay(false, Number.NaN), 2000)
    const running = {
        available: true,
        hasSandbox: true,
        state: 'running',
        desktop: true,
        desktopOffered: true,
        botWorking: false,
        pausedByPersonAt: null,
        hold: null,
    }
    assert.equal(screenLive(true, true, running), true)
    assert.equal(screenLive(false, true, running), false)
    assert.equal(screenLive(true, false, running), false)
    assert.equal(screenLive(true, true, { ...running, state: 'paused' }), false)
    assert.equal(screenLive(true, true, { ...running, desktop: false }), false)
    assert.equal(screenLive(true, true, undefined), false)
})

test('sandbox input opens waiting requests instead of posting an ordinary approval', () => {
    for (const kind of ['handover', 'ask_secret'])
        for (const separator of ['.', '_']) assert.equal(needsSandboxInput('computer' + separator + kind), true)
    for (const name of ['time_now', 'computer_click', 'computer_type']) assert.equal(needsSandboxInput(name), false)
})
