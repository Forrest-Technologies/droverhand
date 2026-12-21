import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { sandboxTerminal } from '../src/sandboxTerminalTransport.ts'

const space = randomUUID()
const bot = randomUUID()
const account = 'sample@example.test'
const origin = 'https://sample.example.test'

function socket() {
    const sent = []
    const fake = {
        sent,
        send(data) { sent.push(data) },
        close() { fake.onclose?.() },
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
    }
    queueMicrotask(() => fake.onopen?.())
    return fake
}

test('sandboxTerminal attaches, writes, resizes and closes without drawing', async () => {
    const calls = []
    const fake = socket()
    const data = []
    const closed = []
    const session = await sandboxTerminal({
        account, space, bot,
        origin,
        onData: text => data.push(text),
        onClose: problem => closed.push(problem),
        signal: new AbortController().signal,
        request: async (method, path, body) => {
            calls.push([method, path, body])
            if (path.endsWith('/sandbox')) return { status: 200, value: { terminal: true } }
            if (method === 'GET' && path.endsWith('/terminals')) {
                return { status: 200, value: [{ terminalId: 'abc', startedAt: '2026-12-21T00:00:00Z' }] }
            }
            throw new Error(path)
        },
        connect: async () => fake,
    })
    fake.onmessage?.({ data: new TextEncoder().encode('hello') })
    session.write('pwd\n')
    session.resize(100, 40)
    session.close()
    assert.deepEqual(data, ['hello'])
    assert.equal(fake.sent[0] instanceof Uint8Array, true)
    assert.equal(new TextDecoder().decode(fake.sent[0]), 'pwd\n')
    assert.equal(fake.sent[1], JSON.stringify({ type: 'resize', columns: 100, rows: 40 }))
    assert.deepEqual(closed, [undefined])
    assert.equal(calls.some(call => call[1].includes('/commands')), false)
})

test('a provider without terminals fails closed and does not send a command', async () => {
    const calls = []
    const closed = []
    await assert.rejects(
        () => sandboxTerminal({
            account, space, bot, origin,
            onData: () => {},
            onClose: problem => closed.push(problem),
            signal: new AbortController().signal,
            request: async (method, path) => {
                calls.push([method, path])
                return { status: 200, value: { terminal: false } }
            },
            connect: async () => { throw new Error('no socket') },
        }),
        /no terminals/,
    )
    assert.deepEqual(closed, ["This server's sandbox provider has no terminals."])
    assert.equal(calls.some(call => String(call[1]).includes('/commands')), false)
})

test('member, missing bot and aborted opens are refused', async () => {
    await assert.rejects(
        () => sandboxTerminal({
            account, space, bot, origin,
            onData: () => {}, onClose: () => {},
            signal: new AbortController().signal,
            request: async () => ({ status: 403, value: {} }),
        }),
        /owners and admins/,
    )
    await assert.rejects(
        () => sandboxTerminal({
            account, space, bot, origin,
            onData: () => {}, onClose: () => {},
            signal: new AbortController().signal,
            request: async () => ({ status: 404, value: {} }),
        }),
        /not here/,
    )
    const aborted = new AbortController()
    aborted.abort()
    await assert.rejects(
        () => sandboxTerminal({
            account, space, bot, origin,
            onData: () => {}, onClose: () => {},
            signal: aborted.signal,
            request: async () => ({ status: 200, value: { terminal: true } }),
        }),
        error => error.name === 'AbortError',
    )
})
