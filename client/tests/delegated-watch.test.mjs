import assert from 'node:assert/strict'
import test from 'node:test'
import { ApiError } from '../src/http.ts'
import {
    delegatedWatchFailed,
    delegatedWatchRefreshMs,
    delegatedWatchUnavailable,
    watchDelegatedWork,
} from '../src/delegatedWatch.ts'

const thread = '11111111-1111-4111-8111-111111111111'
const other = '22222222-2222-4222-8222-222222222222'
const run = '33333333-3333-4333-8333-333333333333'

function history(extra = {}) {
    return {
        summary: {
            id: thread,
            botId: '44444444-4444-4444-8444-444444444444',
            isMain: false,
            isShared: false,
            lastActivityAt: '2026-12-21T12:00:00.000Z',
            ...extra.summary,
        },
        pageSize: 50,
        hasEarlier: false,
        messages: extra.messages ?? [{
            id: '55555555-5555-4555-8555-555555555555',
            role: 'user',
            text: 'Find the missing total.',
            runId: run,
            pending: false,
            tools: [],
            files: [],
        }],
        ...extra,
        summary: {
            id: thread,
            botId: '44444444-4444-4444-8444-444444444444',
            isMain: false,
            isShared: false,
            lastActivityAt: '2026-12-21T12:00:00.000Z',
            ...extra.summary,
        },
    }
}

function deferred() {
    let resolve
    let reject
    const promise = new Promise((ok, fail) => {
        resolve = ok
        reject = fail
    })
    return { promise, resolve, reject }
}

async function flush() {
    await Promise.resolve()
    await Promise.resolve()
}

function watch(request, extras = {}) {
    const pages = []
    const errors = []
    const stop = watchDelegatedWork({
        request,
        thread: extras.thread ?? thread,
        onHistory: page => pages.push(page),
        onError: (message, retrying) => errors.push({ message, retrying }),
    })
    return { pages, errors, stop }
}

test('the first authorized latest-page read starts immediately and omits activeRunId', async () => {
    const calls = []
    const first = deferred()
    const { pages, stop } = watch(async (action, args) => {
        calls.push({ action, args })
        return first.promise
    })
    await flush()
    assert.equal(calls.length, 1)
    assert.deepEqual(calls[0], { action: 'history', args: { thread, delegated: true } })
    first.resolve(history())
    await flush()
    assert.equal(pages.length, 1)
    assert.equal(pages[0].summary.activeRunId, undefined)
    stop()
})

test('missing activeRunId does not stop bounded single-flight refresh', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const calls = []
    let inflight = 0
    let peak = 0
    const { pages, stop } = watch(async (action, args) => {
        calls.push({ action, args })
        inflight += 1
        peak = Math.max(peak, inflight)
        await Promise.resolve()
        inflight -= 1
        return history()
    })
    await flush()
    assert.equal(pages.length, 1)
    t.mock.timers.tick(delegatedWatchRefreshMs)
    await flush()
    await flush()
    assert.equal(calls.length, 2)
    assert.equal(pages.length, 2)
    assert.equal(peak, 1)
    assert.ok(calls.every(call => call.action === 'history' && call.args.delegated === true && !call.args.before))
    stop()
    t.mock.timers.tick(delegatedWatchRefreshMs * 3)
    await flush()
    assert.equal(calls.length, 2)
})

test('cleanup ignores a late history page and starts no further reads', async () => {
    const first = deferred()
    const calls = []
    const { pages, errors, stop } = watch(async (action, args) => {
        calls.push({ action, args })
        return first.promise
    })
    await flush()
    stop()
    first.resolve(history())
    await flush()
    assert.equal(pages.length, 0)
    assert.equal(errors.length, 0)
    assert.equal(calls.length, 1)
})

test('an older in-flight read cannot replace a newer page after restart', async () => {
    const first = deferred()
    const second = deferred()
    const pending = [first, second]
    const request = async () => pending.shift().promise
    const early = watch(request)
    await flush()
    early.stop()
    const next = watch(request)
    await flush()
    second.resolve(history({ messages: [{ id: 'newer', role: 'assistant', text: 'Later.', tools: [], files: [] }] }))
    await flush()
    first.resolve(history({ messages: [{ id: 'older', role: 'assistant', text: 'Earlier.', tools: [], files: [] }] }))
    await flush()
    assert.equal(early.pages.length, 0)
    assert.equal(next.pages.length, 1)
    assert.equal(next.pages[0].messages[0].text, 'Later.')
    next.stop()
})

test('transient failures keep retrying as retrying errors and recover', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    let reads = 0
    const { pages, errors, stop } = watch(async () => {
        reads += 1
        if (reads < 3) throw new ApiError(503, 'The server refused the request (503).')
        return history()
    })
    await flush()
    assert.deepEqual(errors, [{ message: delegatedWatchFailed, retrying: true }])
    t.mock.timers.tick(500)
    await flush()
    await flush()
    assert.equal(errors.length, 2)
    assert.equal(errors[1].retrying, true)
    t.mock.timers.tick(1000)
    await flush()
    await flush()
    assert.equal(pages.length, 1)
    assert.equal(reads, 3)
    stop()
})

test('exhausted transient retries stop with a retrying error', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    let reads = 0
    const { pages, errors, stop } = watch(async () => {
        reads += 1
        throw new ApiError(0, 'The request ran out of time.')
    })
    await flush()
    t.mock.timers.tick(500)
    await flush()
    await flush()
    t.mock.timers.tick(1000)
    await flush()
    await flush()
    t.mock.timers.tick(2000)
    await flush()
    await flush()
    assert.equal(pages.length, 0)
    assert.equal(reads, 4)
    assert.ok(errors.every(item => item.message === delegatedWatchFailed && item.retrying === true))
    t.mock.timers.tick(delegatedWatchRefreshMs * 2)
    await flush()
    assert.equal(reads, 4)
    stop()
})

test('denied access stops immediately and is not marked retrying', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    let reads = 0
    const { pages, errors, stop } = watch(async () => {
        reads += 1
        throw new ApiError(404, 'Not Found')
    })
    await flush()
    assert.equal(pages.length, 0)
    assert.deepEqual(errors, [{ message: delegatedWatchUnavailable, retrying: false }])
    t.mock.timers.tick(delegatedWatchRefreshMs * 2)
    await flush()
    assert.equal(reads, 1)
    stop()
})

test('stale scope and a mismatched thread are access loss, not retries', async () => {
    const stale = watch(async () => {
        throw new Error('This request belongs to another space.')
    })
    await flush()
    assert.deepEqual(stale.errors, [{ message: delegatedWatchUnavailable, retrying: false }])
    stale.stop()

    const mismatch = watch(async () => history({ summary: { id: other } }))
    await flush()
    assert.equal(mismatch.pages.length, 0)
    assert.deepEqual(mismatch.errors, [{ message: delegatedWatchUnavailable, retrying: false }])
    mismatch.stop()
})

test('the watcher never writes, watches a run, or marks the thread seen', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const actions = []
    const { stop } = watch(async (action, args) => {
        actions.push(action)
        assert.equal(args.delegated, true)
        assert.equal(args.thread, thread)
        return history()
    })
    await flush()
    t.mock.timers.tick(delegatedWatchRefreshMs)
    await flush()
    await flush()
    stop()
    assert.deepEqual(actions, ['history', 'history'])
})
