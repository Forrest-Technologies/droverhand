import test from 'node:test'
import assert from 'node:assert/strict'
import { createAndroidEntryTransport, createAndroidStreamingFetch, androidDeviceStore } from '../src/androidLiveEntry.ts'
import { sendHttp } from '../src/http.ts'
import { followRun } from '../src/sse.ts'

function memoryStorage(sessionOnly = false) {
    const values = new Map()
    return {
        async status() {
            return { available: !sessionOnly, sessionOnly }
        },
        async get(key) {
            return values.get(key) ?? null
        },
        async set(key, value) {
            values.set(key, value)
        },
        async remove(key) {
            values.delete(key)
        },
        async clearPrefix(prefix) {
            for (const key of Array.from(values.keys())) {
                if (key.startsWith(prefix)) values.delete(key)
            }
        },
        values,
    }
}

function httpInit(signal = new AbortController().signal) {
    return {
        method: 'GET',
        headers: new Headers(),
        redirect: 'manual',
        credentials: 'omit',
        signal,
    }
}

test('sample entry stays on the labeled fixture and its file picker', async () => {
    let picked = 0
    const transport = createAndroidEntryTransport({
        live: false,
        secureStorage: memoryStorage(),
        pickFile: async () => {
            picked += 1
            return null
        },
    })
    assert.equal(await transport('address'), 'https://sample.droverhand.local')
    assert.equal(await transport('attach', { space: 'sample-space-ops', account: 'sample:ada@example.com' }), null)
    assert.equal(picked, 1)
})

test('live entry uses the shared client and does not fall back to the sample fixture', async () => {
    let fetched = 0
    let picked = 0
    const transport = createAndroidEntryTransport({
        live: true,
        secureStorage: memoryStorage(),
        pickFile: async () => {
            picked += 1
            return null
        },
        fetch: async () => {
            fetched += 1
            throw new Error('themes does not use the network')
        },
        attachmentFetch: async () => {
            throw new Error('themes does not upload a file')
        },
    })
    assert.equal(await transport('address'), null)
    const themes = await transport('themes')
    assert.equal(themes[0].id, 'daybreak')
    assert.equal(themes[0].variants[0].light.light, true)
    assert.equal(themes[0].variants[0].dark.light, false)
    await assert.rejects(() => transport('attach', { space: 's', account: 'a' }), /Sign in before continuing/)
    assert.equal(fetched, 0)
    assert.equal(picked, 0)
})

test('live entry fails closed when the streaming adapter is missing', () => {
    assert.throws(
        () =>
            createAndroidEntryTransport({
                live: true,
                secureStorage: memoryStorage(),
                pickFile: async () => null,
            }),
        /Live Android networking is unavailable/,
    )
    assert.throws(() => createAndroidStreamingFetch(undefined), /Live Android networking is unavailable/)
})

test('live entry fails closed when attachment HTTP is missing', () => {
    assert.throws(
        () =>
            createAndroidEntryTransport({
                live: true,
                secureStorage: memoryStorage(),
                pickFile: async () => null,
                fetch: async () => {
                    throw new Error('JSON fetch is not enough for attachments')
                },
            }),
        /Live Android attachment HTTP is unavailable/,
    )
})

test('the Android live entry wires files and binary attachment HTTP', async () => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const entry = readFileSync(resolve(import.meta.dirname, '../index.android.js'), 'utf8')
    assert.match(entry, /attachmentFetch: live \? createAndroidAttachmentFetch\(http\)/)
    assert.match(entry, /files: live \? createAndroidFileOperations\(androidFilesNative\(\)\)/)
    assert.match(entry, /push: live \? androidPushOptions\(pushNative, createAndroidExpoFetch\(http\)\)/)
    assert.match(entry, /startAndroidPush/)
    assert.doesNotMatch(entry, /pilotRequest/)
    assert.doesNotMatch(entry, /enableNotifications/)
})

test('session-only secure storage is not treated as a saved secret', async () => {
    const storage = memoryStorage(true)
    const store = androidDeviceStore(storage)
    await assert.rejects(() => store.set('drover.native.refresh:https://example.test/', 'refresh-token'), /unavailable/)
    assert.equal(storage.values.size, 0)
    assert.equal(await store.get('drover.native.refresh:https://example.test/'), null)
})

test('session-only Android hosts retain drafts until sign-out', async () => {
    const { createLocalStore } = await import('../src/localScope.ts')
    const storage = memoryStorage(true)
    const store = androidDeviceStore(storage)
    const scope = { origin: 'https://example.test', userId: 'u', spaceId: 's', threadId: 't' }
    const local = createLocalStore(store)
    await local.write(scope, 'draft', 'Sample draft')
    assert.equal(await local.read(scope, 'draft'), 'Sample draft')
    await local.forget(scope.origin, scope.userId)
    assert.equal(await local.read(scope, 'draft'), null)
    assert.equal(storage.values.size, 0)
})

test('persistent secure storage keeps the device secret', async () => {
    const storage = memoryStorage(false)
    const store = androidDeviceStore(storage)
    await store.set('drover.native.refresh:https://example.test/', 'refresh-token')
    assert.equal(await store.get('drover.native.refresh:https://example.test/'), 'refresh-token')
    await store.remove('drover.native.refresh:https://example.test/')
    assert.equal(await store.get('drover.native.refresh:https://example.test/'), null)
})

test('streaming fetch exposes separate Set-Cookie headers and a readable body', async () => {
    const seen = []
    const payload = Buffer.from('{"ok":true}')
    let reads = 0
    const response = await createAndroidStreamingFetch({
        async open(request) {
            seen.push(request)
            return {
                id: request.id,
                status: 200,
                headers: { 'Content-Type': 'application/json' },
                setCookies: [
                    'XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure',
                    'Session=beta; Path=/; HttpOnly; Secure',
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
        'Session=beta; Path=/; HttpOnly; Secure',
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
        fetch: createAndroidStreamingFetch({
            async open(request) {
                return {
                    id: request.id,
                    status: 204,
                    headers: {},
                    setCookies: [
                        'XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure',
                        'Session=beta; Path=/; HttpOnly; Secure',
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
        'Session=beta; Path=/; HttpOnly; Secure',
    ])
})

test('streaming fetch feeds the shared SSE reader and cancels', async () => {
    const frames = [
        'id: 1\nevent: run.delta\ndata: {"seq":1,"runId":"run-1","type":"run.delta","data":"{\\"text\\":\\"Hi\\"}"}\n\n',
        'id: 2\nevent: run.completed\ndata: {"seq":2,"runId":"run-1","type":"run.completed","data":"{\\"status\\":\\"completed\\"}"}\n\n',
    ]
    let cursor = 0
    const cancelled = []
    const fetch = createAndroidStreamingFetch({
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
    const hanging = createAndroidStreamingFetch({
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
