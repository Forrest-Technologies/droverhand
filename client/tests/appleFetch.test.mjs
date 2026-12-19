import test from 'node:test'
import assert from 'node:assert/strict'
import { appleFetch, bindAppleHttp, createAppleStreamingFetch } from '../src/appleFetch.ts'
import { sendHttp } from '../src/http.ts'
import { followRun } from '../src/sse.ts'

function httpInit(signal = new AbortController().signal) {
    return {
        method: 'GET',
        headers: new Headers(),
        redirect: 'manual',
        credentials: 'omit',
        signal,
    }
}

test('appleFetch fails closed when the streaming adapter is missing', async () => {
    bindAppleHttp(null)
    await assert.rejects(() => appleFetch('https://example.test/api/session', httpInit()), /Live Apple networking is unavailable/)
    assert.throws(() => createAppleStreamingFetch(undefined), /Live Apple networking is unavailable/)
    bindAppleHttp(undefined)
})

test('streaming fetch exposes separate Set-Cookie headers and a readable body', async () => {
    const seen = []
    const payload = Buffer.from('{"ok":true}')
    let reads = 0
    const response = await createAppleStreamingFetch({
        async open(request) {
            seen.push(request)
            return {
                id: request.id,
                status: 200,
                headers: { 'Content-Type': 'application/json' },
                setCookies: [
                    'XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure',
                    'Session=beta; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/',
                ],
            }
        },
        async read() {
            reads += 1
            if (reads > 1) return { done: true }
            return { done: false, chunk: payload.toString('base64') }
        },
        async cancel() {},
    })('https://example.test/api/session', {
        ...httpInit(),
        method: 'POST',
        headers: new Headers({
            Accept: 'application/json',
            'Content-Type': 'application/json',
            Cookie: 'XSRF-TOKEN=alpha',
        }),
        body: '{"email":"ada@example.com"}',
    })
    assert.equal(response.status, 200)
    assert.equal(response.ok, true)
    assert.equal(response.headers.get('content-type'), 'application/json')
    assert.equal(response.headers.get('set-cookie'), null)
    assert.deepEqual(response.headers.getSetCookie(), [
        'XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure',
        'Session=beta; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/',
    ])
    assert.equal(await response.text(), '{"ok":true}')
    assert.equal(seen.length, 1)
    assert.equal(seen[0].method, 'POST')
    assert.equal(seen[0].headers.accept, 'application/json')
    assert.equal(seen[0].headers.cookie, 'XSRF-TOKEN=alpha')
    assert.equal(seen[0].body, '{"email":"ada@example.com"}')

    const result = await sendHttp({
        origin: 'https://example.test',
        path: '/api/antiforgery',
        method: 'GET',
        credentials: 'omit',
        fetch: createAppleStreamingFetch({
            async open(request) {
                return {
                    id: request.id,
                    status: 204,
                    headers: {},
                    setCookies: [
                        'XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure',
                        'Session=beta; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/',
                    ],
                }
            },
            async read() {
                return { done: true }
            },
            async cancel() {},
        }),
        timeoutMs: 1_000,
    })
    assert.equal(result.status, 204)
    assert.deepEqual(result.cookies, [
        'XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure',
        'Session=beta; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/',
    ])
})

test('streaming fetch feeds the shared SSE reader and cancels', async () => {
    const frames = [
        'id: 1\nevent: run.delta\ndata: {"seq":1,"runId":"run-1","type":"run.delta","data":"{\\"text\\":\\"Hi\\"}"}\n\n',
        'id: 2\nevent: run.completed\ndata: {"seq":2,"runId":"run-1","type":"run.completed","data":"{\\"status\\":\\"completed\\"}"}\n\n',
    ]
    let cursor = 0
    const cancelled = []
    const fetch = createAppleStreamingFetch({
        async open(request) {
            return {
                id: request.id,
                status: 200,
                headers: { 'Content-Type': 'text/event-stream' },
                setCookies: [],
            }
        },
        async read() {
            if (cursor >= frames.length) return { done: true }
            const chunk = Buffer.from(frames[cursor]).toString('base64')
            cursor += 1
            return { done: false, chunk }
        },
        async cancel(id) {
            cancelled.push(id)
        },
    })
    const seen = []
    const end = await followRun({
        rootRunId: 'run-1',
        afterSeq: 0,
        signal: new AbortController().signal,
        open: (lastSeq, signal) =>
            fetch('https://example.test/api/spaces/space-a/runs/run-1/events', {
                method: 'GET',
                headers: new Headers({ Accept: 'text/event-stream', 'Last-Event-ID': String(lastSeq) }),
                redirect: 'manual',
                credentials: 'omit',
                signal,
            }),
        readRun: async () => null,
        onEvent: (event) => seen.push(event.type),
        onConnection: () => {},
    })
    assert.deepEqual(seen, ['run.delta', 'run.completed'])
    assert.equal(end.status, 'completed')
    assert.equal(cancelled.length, 1)

    let rejectRead
    let readStarted
    const readGate = new Promise((resolve) => {
        readStarted = resolve
    })
    const controller = new AbortController()
    const hanging = createAppleStreamingFetch({
        async open(request) {
            return { id: request.id, status: 200, headers: { 'Content-Type': 'text/event-stream' }, setCookies: [] }
        },
        read() {
            readStarted()
            return new Promise((_, reject) => {
                rejectRead = reject
            })
        },
        async cancel() {
            rejectRead(new Error('The request was cancelled.'))
        },
    })
    const response = await hanging('https://example.test/api/events', httpInit(controller.signal))
    const pending = response.body.getReader().read()
    await readGate
    controller.abort()
    await assert.rejects(pending, (error) => error.name === 'AbortError')
})

test('appleFetch uses a bound native module', async () => {
    bindAppleHttp({
        async open(request) {
            return { id: request.id, status: 204, headers: {}, setCookies: [] }
        },
        async read() {
            return { done: true }
        },
        async cancel() {},
    })
    const response = await appleFetch('https://example.test/api/session', httpInit())
    assert.equal(response.status, 204)
    bindAppleHttp(undefined)
})

test('Apple keeps distinct native request ids and releases empty sign-in responses', async () => {
    const opened = []
    const cancelled = []
    bindAppleHttp({
        async open({ id }) {
            opened.push(id)
            return { id, status: 204, headers: {}, setCookies: [] }
        },
        async read() { throw new Error('unexpected read') },
        async cancel(id) { cancelled.push(id) },
    })
    try {
        const request = { origin: 'https://example.test', method: 'GET', path: '/api/antiforgery',
            credentials: 'omit', fetch: appleFetch, timeoutMs: 5000 }
        await Promise.all([sendHttp(request), sendHttp(request)])
        assert.equal(new Set(opened).size, 2)
        assert.deepEqual(cancelled.sort(), opened.sort())
    } finally {
        bindAppleHttp(undefined)
    }
})
