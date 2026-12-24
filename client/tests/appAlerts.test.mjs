import test, { mock } from 'node:test'
import assert from 'node:assert/strict'
import { alertState, alertsFor, prepareAlert, sendAlert, whileHidden } from '../src/appAlerts.ts'

const alertFor = (...args) => alertsFor(...args)[0]

const quiet = { waitingForYou: false, hasNew: false, failed: false }
const chat = (attention, more) => ({ id: 't1', botId: 'b1', attention: { ...quiet, ...attention }, ...more })
const ended = [{ kind: 'run.finished', threadId: 't1' }]
const waiting = [{ kind: 'approval.waiting', threadId: 't1' }]

test('a new reply, a failure and a waiting approval each give one notice', () => {
    assert.deepEqual(alertFor(ended, [chat()], [chat({ hasNew: true })]), { thread: 't1', bot: 'b1', kind: 'finished' })
    assert.deepEqual(alertFor(ended, [chat()], [chat({ failed: true })]), { thread: 't1', bot: 'b1', kind: 'failed' })
    assert.deepEqual(alertFor(waiting, [chat()], [chat({ waitingForYou: true })]), { thread: 't1', bot: 'b1', kind: 'waiting' })
    // The open chat can already be read, so its run says how it ended.
    assert.deepEqual(alertFor(ended, [chat({}, { activeRunId: 'r1' })], [chat()], 't1'), { thread: 't1', bot: 'b1', kind: 'finished', run: 'r1' })
})

test('an approval comes before a finished run in one burst', () => {
    const other = { ...chat({ waitingForYou: true }), id: 't2', botId: 'b2' }
    assert.equal(alertFor([...ended, { kind: 'approval.waiting', threadId: 't2' }], [chat()], [chat({ hasNew: true }), other]).bot, 'b2')
})

test('stopped runs, helper runs, waiting on a helper and old news stay quiet', () => {
    assert.equal(alertFor(ended, [chat()], [chat()]), undefined)
    assert.equal(alertFor([{ kind: 'run.finished', threadId: 'hidden' }], [chat()], [chat()]), undefined)
    assert.equal(alertFor(ended, [chat()], [chat({ hasNew: true }, { activeRunId: 'r1' })]), undefined)
    assert.equal(alertFor(waiting, [chat()], [chat({}, { activeRunId: 'r1' })]), undefined)
    assert.equal(alertFor(waiting, [chat({ waitingForYou: true })], [chat({ waitingForYou: true })]), undefined)
    assert.equal(alertFor([{ kind: 'thread.changed', threadId: 't2' }], [], [chat({ waitingForYou: true })]), undefined)
})

test('a reconnection reports only what changed while it was away', () => {
    const again = [{ kind: 'reconnected' }]
    assert.equal(alertFor(again, [chat()], [chat({ waitingForYou: true })]).kind, 'input')
    assert.equal(alertFor(again, [chat()], [chat({ hasNew: true })]).kind, 'finished')
    assert.equal(alertFor(again, [chat({ hasNew: true })], [chat({ hasNew: true })]), undefined)
})

test('muted bots and stopped runs are passed over for the next notice', async () => {
    const shown = []
    let wanted = true
    const request = async (action, args) => action === 'run' ? { status: args.run === 'done' ? 'completed' : 'cancelled' }
        : args.bot === 'unknown' ? Promise.reject(new Error('offline')) : { notifies: args.bot !== 'muted' }
    const bots = [{ id: 'b1', name: 'Rowan' }, { id: 'b2', name: 'Wren' }]
    const send = async (...alerts) => {
        const notice = await prepareAlert(request, alerts.map(a => ({ ...a, thread: a.chat ?? a.bot })),
            bots, alerts.map(a => ({ id: a.chat ?? a.bot, botId: a.bot })), 'standard')
        if (notice) sendAlert({ on: () => wanted, show: (title, body, thread) => shown.push([title, body, thread]) }, notice)
    }
    await send({ bot: 'muted', kind: 'waiting' })
    await send({ bot: 'unknown', kind: 'waiting' })
    await send({ bot: 'b1', kind: 'finished', run: 'stopped' })
    assert.deepEqual(shown, [])
    await send({ bot: 'muted', kind: 'waiting' }, { bot: 'b1', chat: 't1', kind: 'waiting' }, { bot: 'b2', kind: 'finished' })
    await send({ bot: 'b2', chat: 't2', kind: 'finished', run: 'done' })
    assert.deepEqual(shown, [['Rowan needs your approval', 'Open DroverHand to answer.', 't1'], ['Wren finished', 'Open DroverHand to read the reply.', 't2']])
    wanted = false
    await send({ bot: 'b1', chat: 't1', kind: 'waiting' })
    assert.equal(shown.length, 2)
})

test('a computer that keeps the choice itself answers with what it saved', async () => {
    let on = false
    const host = { on: () => on, turn: async (next) => void (on = next) }
    assert.deepEqual(await alertState(host, 'notifications'), { status: 'off', problem: null })
    assert.equal((await alertState(host, 'enableNotifications')).status, 'on')
    assert.equal((await alertState(host, 'disableNotifications')).status, 'off')
    await assert.rejects(alertState({ ...host, turn: async () => { throw new Error('refused') } }, 'enableNotifications'))
})

test('an app that started before the network keeps trying until the session is back', async () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    try {
        let listener
        let tries = 0
        let online = false
        const results = []
        const app = { currentState: 'background', addEventListener: (_, heard) => (listener = heard, { remove: () => (listener = undefined) }) }
        const start = async () => {
            ++tries
            if (!online) throw new Error('offline')
            return 'person'
        }
        const pass = async (ms) => {
            mock.timers.tick(ms)
            for (let turn = 0; turn < 5; turn++) await Promise.resolve()
        }
        whileHidden(app, start, (result) => results.push(result), 5, 20)
        for (const [ms, count] of [[4, 0], [1, 1], [9, 1], [1, 2], [20, 3], [20, 4]]) {
            await pass(ms)
            assert.equal(tries, count)
        }
        // A person who sees the problem decides, after one more try.
        app.currentState = 'active'
        listener('active')
        await pass(100)
        assert.equal(tries, 5)
        app.currentState = 'background'
        listener('background')
        online = true
        await pass(20)
        assert.deepEqual(results, ['person'])
        assert.equal(listener, undefined)
        await pass(100)
        assert.equal(tries, 6)

        let answer
        app.currentState = 'active'
        const stop = whileHidden(app, () => new Promise((done) => (answer = done)), (result) => results.push(result))
        listener('active')
        stop()
        answer('too late')
        await pass(0)
        assert.equal(results.length, 1)
    } finally {
        mock.timers.reset()
    }
})

test('only Detailed reads a reply and only from the same visible conversation revision', async () => {
    const target = chat({ hasNew: true }, { lastActivityAt: '2026-12-21T18:00:00Z', title: 'Trail conditions' })
    const alerts = alertsFor(ended, [chat()], [target])
    const bots = [{ id: 'b1', name: 'Rowan' }]
    const calls = []
    const reply = { role: 'assistant', text: 'Ready\n\u202enow' }
    const page = { summary: target, messages: [reply] }
    const request = async (action, args) => {
        calls.push(action)
        if (action === 'botNotify') return { notifies: true }
        assert.deepEqual(args, { thread: 't1' })
        return page
    }
    const prepare = level => prepareAlert(request, alerts, bots, [target], level)
    assert.deepEqual(await prepare('private'), {
        title: 'DroverHand', body: 'Open the app to see an update.', thread: 't1', level: 'private',
    })
    assert.equal((await prepare('standard')).title, 'Rowan finished')
    assert.deepEqual(calls, ['botNotify', 'botNotify'])
    assert.equal((await prepare('detailed')).body, 'Ready now')
    reply.text = '🐎'.repeat(150)
    assert.equal((await prepare('detailed')).body, '🐎'.repeat(139) + '…')
    for (const unsafe of [{ withheld: true }, { pending: true }, { role: 'user' }]) {
        page.messages = [{ ...reply, ...unsafe }]
        assert.equal((await prepare('detailed')).body, target.title)
    }
    page.messages = [reply]
    page.summary = { ...target, lastActivityAt: '2026-12-21T19:00:00Z' }
    assert.equal((await prepare('detailed')).body, target.title)
    assert.equal(await prepareAlert(request, alerts, bots, [{ ...target, botId: 'b2' }], 'detailed'), undefined)
})

test('input requests do not expose conversation details or imply approval', async () => {
    const target = chat({ waitingForYou: true }, { title: 'Sensitive title' })
    const news = alertsFor([{ kind: 'thread.changed', threadId: target.id }], [chat()], [target])
    const item = await prepareAlert(async () => ({ notifies: true }), news, [], [target], 'detailed')
    assert.equal(item.title, 'A bot needs your input')
    assert.equal(item.body, 'Open DroverHand to respond.')
})
