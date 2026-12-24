import assert from 'node:assert/strict'
import test from 'node:test'
import { openScreen, openTerminal, screenQueue } from '../src/sandboxSessions.ts'
import { terminalKey, screenKey } from '../src/sandboxKeys.ts'
import { TerminalGrid } from '../src/terminalGrid.ts'
import { readSandboxStatus } from '../src/botSandbox.ts'
import { readScreenStatus } from '../src/screenAccess.ts'

const render = grid => grid.lines().map(runs => runs.map(cell => cell.text).join('').trimEnd())

test('capabilities distinguish an explicit refusal from a server without flags', () => {
    const status = { available: true, hasSandbox: true, state: 'running', desktop: true,
        desktopOffered: true, botWorking: false }
    assert.equal(readSandboxStatus(status).terminal, undefined)
    assert.equal(readSandboxStatus({ ...status, terminal: false }).terminal, false)
    assert.equal(readScreenStatus({ ...status, screenStream: false }).screenStream, false)
    assert.equal(readScreenStatus({ ...status, screenStream: true }).screenStream, true)
})

test('screen and terminal attach through the scoped request and forward cancellation', async () => {
    for (const [open, name, callback] of [[openScreen, 'sandboxLiveScreen', 'onFrame'], [openTerminal, 'sandboxTerminal', 'onData']]) {
        const signal = new AbortController().signal
        const receive = () => {}
        const onClose = () => {}
        const session = {}
        const request = async (action, args) => {
            assert.equal(action, name)
            assert.deepEqual(args, { bot: 'sample', signal, [callback]: receive, onClose })
            return session
        }
        assert.equal(await open({ request, bot: 'sample', signal, receive, onClose }), session)
    }
})

test('terminal renders split control sequences, carriage returns, tabs, erase and a temporary screen', () => {
    const grid = new TerminalGrid()
    grid.resize(16, 3)
    grid.write('waiting\rready\x1b[')
    grid.write('K\r\na\tb\bZ')
    assert.deepEqual(render(grid), ['ready', 'a       Z'])
    grid.write('\x1b[?1049h\x1b[2J\x1b[2;3H\x1b[1;31mSample')
    assert.deepEqual(render(grid), ['', '  Sample'])
    assert.deepEqual(grid.lines()[1][1], { text: 'Sample', bold: true, color: 1, cursor: false })
    grid.write('\x1b[?1049l')
    assert.deepEqual(render(grid), ['ready', 'a       Z'])
})

test('terminal treats title, clipboard, link, device queries and split escape strings as inert', () => {
    const grid = new TerminalGrid()
    for (const ch of 'ab\x1b]0;sample\x07\x1b]52;c;sample\x1b\\\x1b[6n\x1bPsample\x1b\\\x1b]8;;https://example.test\x07cd\x1b]8;;\x07') grid.write(ch)
    assert.deepEqual(render(grid), ['abcd'])
    grid.write('\x1b[' + '9'.repeat(5000) + 'H!')
    assert.deepEqual(render(grid), ['abcd!'])
})

test('terminal wraps, scrolls, fits wide characters and bounds both pages on resize', () => {
    const grid = new TerminalGrid()
    grid.resize(4, 2)
    grid.write('a\u0301界xy')
    assert.deepEqual(render(grid), ['a\u0301界x', 'y'])
    grid.write('\r\nlast')
    assert.deepEqual(render(grid), ['y', 'last'])
    grid.write('\x1b[?1049hsample')
    grid.resize(3, 1)
    assert.deepEqual(render(grid), ['le'])
    grid.write('\x1b[?1049l')
    assert.deepEqual(render(grid), ['las'])
})

test('keyboard maps shell control bytes and screen gestures without sharing a command string', () => {
    assert.equal(terminalKey({ key: 'c', ctrlKey: true }), '\x03')
    assert.equal(terminalKey({ key: 'Tab', shiftKey: true }), '\x1b[Z')
    assert.equal(terminalKey({ key: 'F5' }), '\x1b[15~')
    assert.equal(terminalKey({ key: 'ArrowRight' }), '\x1b[C')
    assert.deepEqual(screenKey({ key: 'PageUp' }), { kind: 'key', keys: ['page_up'] })
    assert.deepEqual(screenKey({ key: 'T', ctrlKey: true, shiftKey: true }), { kind: 'key', keys: ['ctrl', 'shift', 't'] })
    assert.deepEqual(screenKey({ key: '?' }), { kind: 'type', text: '?' })
    assert.equal(screenKey({ key: 'Unidentified' }), undefined)
})

test('hand back waits for ordered input, and failed input cancels all remaining keys', async () => {
    for (const fail of [false, true]) {
        const events = []
        const gate = Promise.withResolvers()
        const queue = screenQueue({
            async input(n) {
                events.push(n)
                await gate.promise
            },
            async releaseControl() { events.push('released') },
        }, () => events.push('failed'))
        for (let n = 0; n < 10; n++) queue.send(n)
        const released = queue.release()
        await Promise.resolve()
        assert.deepEqual(events, [0])
        if (fail) gate.reject(new Error())
        else gate.resolve()
        assert.equal(await released, !fail)
        assert.deepEqual(events, fail ? [0, 'failed'] : [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 'released'])
    }
})

test('a long text goes in order before later keys and fills one place of the queue', async () => {
    const events = []
    const queue = screenQueue({ async input(n) { events.push(n) }, async releaseControl() {} }, () => assert.fail())
    const text = Array.from({ length: 100 }, (_, n) => n)
    queue.send(...text)
    queue.send('enter')
    while (events.length <= text.length) await Promise.resolve()
    assert.equal(await queue.release(), true)
    assert.deepEqual(events, [...text, 'enter'])
})

test('handing back ends a long text between two parts, and nothing follows it', async () => {
    const events = []
    const gate = Promise.withResolvers()
    const queue = screenQueue({
        async input(n) {
            events.push(n)
            await gate.promise
        },
        async releaseControl() { events.push('released') },
    }, () => assert.fail())
    queue.send('first', 'second', 'third')
    queue.send('enter')
    await Promise.resolve()
    const released = queue.release()
    gate.resolve()
    assert.equal(await released, true)
    assert.equal(queue.wasCut(), true)
    assert.deepEqual(events, ['first', 'released'])
})

test('input during a long text never ends the session', async () => {
    const events = []
    const gate = Promise.withResolvers()
    const queue = screenQueue({
        async input(event) {
            events.push(event)
            await gate.promise
        },
        async releaseControl() {},
    }, () => assert.fail())
    queue.send('first', 'second')
    for (let n = 0; n < 1000; n++) assert.equal(queue.send({ kind: 'scroll' }), true)
    for (let n = 0; n < 63; n++) assert.equal(queue.send(n), true)
    assert.equal(queue.send('refused'), false)
    gate.resolve()
    while (events.length < 65) await Promise.resolve()
    assert.equal(queue.send({ kind: 'scroll' }), true)
    assert.equal(await queue.release(), true)
    assert.equal(queue.wasCut(), false)
    assert.deepEqual(events, ['first', 'second', ...Array.from({ length: 63 }, (_, n) => n), { kind: 'scroll' }])
})

test('a long text that waits when the person hands back is never started', async () => {
    const events = []
    const queue = screenQueue({
        async input(n) { events.push(n) },
        async releaseControl() { events.push('released') },
    }, () => assert.fail())
    queue.send('click')
    queue.send('first', 'second')
    assert.equal(await queue.release(), true)
    assert.equal(queue.wasCut(), true)
    assert.deepEqual(events, ['click', 'released'])
})

test('scrolling never ends the session, however slowly the sandbox answers', async () => {
    const events = []
    const gate = Promise.withResolvers()
    const queue = screenQueue({
        async input(event) {
            events.push(event)
            await gate.promise
        },
        async releaseControl() {},
    }, () => assert.fail())
    queue.send('text')
    for (let n = 0; n < 1000; n++) queue.send({ kind: 'scroll' })
    queue.send('enter')
    gate.resolve()
    assert.equal(await queue.release(), true)
    assert.equal(events.length, 9)
    assert.equal(events.at(-1), 'enter')
})

test('leaving or exceeding the queue bound never sends queued keys to a later session', async () => {
    for (const cancel of [true, false]) {
        let failures = 0
        const queue = screenQueue({ input() { assert.fail() } }, () => failures++)
        if (cancel) queue.cancel()
        for (let n = 0; n < 1000; n++) queue.send(n)
        assert.equal(await queue.release(), false)
        assert.equal(failures, cancel ? 0 : 1)
    }
})
