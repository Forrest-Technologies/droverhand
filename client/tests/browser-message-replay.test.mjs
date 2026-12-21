import test from 'node:test'
import assert from 'node:assert/strict'
import { createBrowserFetch } from '../src/browserFetch.ts'

const origin = 'https://app.example'
const space = '11111111-1111-4111-8111-111111111111'
const thread = '22222222-2222-4222-8222-222222222222'
const sendPath = `${origin}/api/spaces/${space}/threads/${thread}/messages`
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

function capture() {
    const seen = []
    const fetch = createBrowserFetch({
        pageOrigin: origin,
        fetch: async (url, init) => {
            seen.push({
                url,
                method: init.method,
                key: init.headers.get('Idempotency-Key'),
            })
            return {
                ok: true,
                status: 202,
                type: 'basic',
                headers: { get: () => null },
                text: async () => '',
            }
        },
    })
    return { fetch, seen }
}

function post(fetch, url, headers = {}) {
    return fetch(url, {
        method: 'POST',
        headers: new Headers(headers),
        body: '{"text":"Hello"}',
        redirect: 'manual',
        credentials: 'include',
        signal: new AbortController().signal,
    })
}

test('browser chat send gets one request identity before the network', async () => {
    const { fetch, seen } = capture()
    await post(fetch, sendPath)
    assert.equal(seen.length, 1)
    assert.match(seen[0].key, uuid)
})

test('each deliberate browser send gets a fresh identity', async () => {
    const { fetch, seen } = capture()
    await post(fetch, sendPath)
    await post(fetch, sendPath)
    assert.equal(seen.length, 2)
    assert.match(seen[0].key, uuid)
    assert.match(seen[1].key, uuid)
    assert.notEqual(seen[0].key, seen[1].key)
})

test('a caller-supplied identity is kept for a transparent replay of the same send', async () => {
    const { fetch, seen } = capture()
    const key = '33333333-3333-4333-8333-333333333333'
    await post(fetch, sendPath, { 'Idempotency-Key': key })
    await post(fetch, sendPath, { 'Idempotency-Key': key })
    assert.deepEqual(
        seen.map((row) => row.key),
        [key, key],
    )
})

test('browser identity is not added to reads or other message writes', async () => {
    const { fetch, seen } = capture()
    await fetch(sendPath, {
        method: 'GET',
        headers: new Headers(),
        redirect: 'manual',
        credentials: 'include',
        signal: new AbortController().signal,
    })
    await post(fetch, `${sendPath}/44444444-4444-4444-8444-444444444444/edit`)
    await post(fetch, `${origin}/api/spaces/${space}/threads/${thread}/seen`)
    assert.deepEqual(
        seen.map((row) => row.key),
        [null, null, null],
    )
})
