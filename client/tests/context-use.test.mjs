import assert from 'node:assert/strict'
import test from 'node:test'
import { createChatTyping, handleTyping } from '../src/chatTyping.ts'
import { handleContext, shortenWaitMs } from '../src/contextHandlers.ts'
import { contextRows, contextTotal, readContext, readShortened } from '../src/contextUse.ts'
import { openHttp } from '../src/http.ts'

const space = '99999999-9999-4999-8999-999999999999'
const thread = '16161616-1616-4161-8161-161616161616'
const path = `/api/spaces/${space}/threads/${thread}/context`
function use(more = {}) {
    return {
        tokens: 14100,
        parts: [
            { part: 'spaceInstructions', tokens: 300 },
            { part: 'instructions', tokens: 1200 },
            { part: 'outputStyle', tokens: 100 },
            { part: 'tools', tokens: 4000 },
            { part: 'notesAndSkills', tokens: 500 },
            { part: 'summary', tokens: 0 },
            { part: 'messages', tokens: 8000 },
        ],
        ring: { contextSize: 64000, percent: 22 },
        ...more,
    }
}
const sum = rows => rows.reduce((total, row) => total + row.tokens, 0)

test('Parts sum to the reported total', () => {
    const read = readContext(use())
    const rows = contextRows(read)
    assert.equal(sum(rows), read.tokens)
    assert.deepEqual(rows.map(row => row.name), ['Space instructions for every bot', 'Instructions', 'Your reply style',
        'Tools', 'Notes and skills', 'Recent messages'])
    assert.equal(rows[2].share, 'Under 1%')
    assert.equal(rows[5].share, '57%')
    assert.equal(contextTotal(read), '14,100 of 64,000 tokens')
    // A part a newer server adds is still counted, or the rows would no longer add up.
    const newer = readContext(use({ tokens: 14150, parts: [...use().parts, { part: 'somethingNew', tokens: 50 }] }))
    assert.equal(sum(contextRows(newer)), 14150)
    assert.equal(contextRows(newer).at(-1).name, 'Everything else')
})

test('Unknown context size returns no ring', () => {
    const read = readContext(use({ ring: null }))
    assert.equal(read.ring, undefined)
    assert.equal(contextTotal(read), '14,100 tokens')
    assert.deepEqual(readContext({ tokens: 0, parts: [], ring: null }), { tokens: 0, parts: [] })
    assert.throws(() => readContext({ tokens: 1, parts: [{ part: 'tools' }], ring: null }), /could not be read/)
    assert.throws(() => readShortened({}), /could not be read/)
})

test('Shorten now runs summarization', async () => {
    const calls = []
    const http = {
        spaceId: space,
        async request(method, address, body) {
            calls.push({ method, address, body })
            return { status: 200, value: method === 'POST' ? { more: calls.length < 3 } : use() }
        },
    }
    assert.equal((await handleContext(http, 'context', { thread })).ring.percent, 22)
    assert.deepEqual(await handleContext(http, 'shortenContext', { thread }), { more: true })
    assert.deepEqual(await handleContext(http, 'shortenContext', { thread }), { more: false })
    assert.deepEqual(calls.map(call => call.method + ' ' + call.address), ['GET ' + path, 'POST ' + path + '/shorten', 'POST ' + path + '/shorten'])
    await assert.rejects(handleContext(http, 'context', { thread: 'x' }), /Choose a conversation/)
})

test('Shortening is given longer than the server’s own time', async () => {
    assert.ok(shortenWaitMs > 240_000)
    // The wait is the request's own: a short one gives up, whatever the usual time is.
    await assert.rejects(openHttp({
        url: 'https://sample.test/a', method: 'POST', credentials: 'omit', timeoutMs: 5,
        fetch: (_url, init) => new Promise((_done, fail) =>
            init.signal.addEventListener('abort', () => fail(Object.assign(new Error('stopped'), { name: 'AbortError' })))),
    }))
})

test('The ring can be switched off on this device and stays off', async () => {
    const kept = new Map()
    const store = { get: async key => kept.get(key) ?? null, set: async (key, value) => { kept.set(key, value) }, delete: async () => {} }
    assert.equal((await handleTyping(createChatTyping(store), 'one')).contextRing, true)
    await handleTyping(createChatTyping(store), 'one', { contextRing: false })
    const again = await handleTyping(createChatTyping(store), 'one')
    assert.equal(again.contextRing, false)
    assert.equal(again.statusBar, true)
    await assert.rejects(handleTyping(createChatTyping(store), 'one', { contextRing: 'no' }), /how full the context is/)
})
