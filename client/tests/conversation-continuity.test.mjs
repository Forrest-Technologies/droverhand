import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { createApiTransport } from '../src/actions.ts'
import { createDroverClient } from '../src/api.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import {
    createConversationDraft,
    matchingSend,
    requireParts,
    safeParts,
    sendDigest,
    uncertainSend,
} from '../src/conversationDraft.ts'
import { createLocalStore, localKey } from '../src/localScope.ts'
import { memoryStore } from '../src/session.ts'
import { followRun } from '../src/sse.ts'
import { browserDraftStore } from '../src/browserLiveEntry.ts'

const password = 'correct-horse-battery'
const draftText = 'unsent draft phrase'
const user = {
    userId: 'user-1',
    email: 'ada@example.com',
    displayName: 'Ada',
    spaces: [
        { id: 'space-a', kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
        { id: 'space-b', kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
    ],
}
const otherUser = { ...user, userId: 'user-2', email: 'bea@example.com', displayName: 'Bea' }

test('saved parts keep uploaded references and drop raw file bytes', () => {
    const cleaned = requireParts(
        JSON.stringify({
            files: [
                {
                    id: 'file-1',
                    name: 'notes.txt',
                    size: 4,
                    contentType: 'text/plain',
                    kind: 'text',
                    bytes: [1, 2, 3, 4],
                    base64: 'ZmlsZQ==',
                },
            ],
            quote: { id: 'message-1', text: 'Quoted' },
        }),
    )
    assert.deepEqual(cleaned, {
        files: [{ id: 'file-1', name: 'notes.txt', size: 4, contentType: 'text/plain', kind: 'text' }],
        quote: { id: 'message-1', text: 'Quoted' },
    })
    assert.equal(JSON.stringify(cleaned).includes('ZmlsZQ=='), false)
    assert.deepEqual(safeParts('{'), { files: [] })
    assert.deepEqual(requireParts('{"files":[{"name":"file"}]}').files, [])
    assert.throws(() => requireParts('{'), /could not be read/)
})

test('a pending send matches only a later owned message with the same text and files', () => {
    const mark = {
        digest: sendDigest('Hello', ['file-1'], 'quote-1'),
        startedAt: Date.parse('2026-12-21T12:00:00.000Z'),
        fileIds: ['file-1'],
        quoteId: 'quote-1',
    }
    const older = message('old', 'Hello', '2026-12-20T12:00:00.000Z', ['file-1'], 'quote-1')
    const recent = message('recent', 'Hello', '2026-12-21T11:56:00.000Z', ['file-1'], 'quote-1')
    const invalid = message('bad', 'Hello', 'not-a-date', ['file-1'], 'quote-1')
    const match = message('new', 'Hello', '2026-12-21T12:00:01.000Z', ['file-1'], 'quote-1')
    assert.equal(matchingSend([older], mark, 'Hello', ['file-1'], 'quote-1'), undefined)
    assert.equal(matchingSend([recent], mark, 'Hello', ['file-1'], 'quote-1'), undefined)
    assert.equal(matchingSend([invalid], mark, 'Hello', ['file-1'], 'quote-1'), undefined)
    assert.equal(uncertainSend([invalid], mark, 'Hello', ['file-1'], 'quote-1'), true)
    assert.equal(matchingSend([older, match], mark, 'Hello', ['file-1'], 'quote-1')?.id, 'new')
    assert.equal(matchingSend([match], mark, 'Changed', ['file-1'], 'quote-1'), undefined)
})

test('clearAccepted keeps newer draft text, files, and quote', async () => {
    const memory = new Map()
    const scope = { origin: 'http://127.0.0.1:9', userId: 'user-1', spaceId: 'space-a', threadId: 'thread-1' }
    const drafts = createConversationDraft({
        read: async (held, kind) => memory.get(`${held.threadId}:${kind}`) ?? null,
        write: async (held, kind, text) => {
            if (!text) memory.delete(`${held.threadId}:${kind}`)
            else memory.set(`${held.threadId}:${kind}`, text)
        },
    })
    await drafts.writeDraft(scope, 'Hello again')
    await drafts.writeParts(
        scope,
        JSON.stringify({
            files: [
                { id: 'file-1', name: 'notes.txt', size: 4 },
                { id: 'file-2', name: 'later.txt', size: 2 },
            ],
            quote: { id: 'quote-2', text: 'Changed' },
        }),
    )
    await drafts.clearAccepted(scope, 'Hello', ['file-1'], 'quote-1')
    assert.equal(await drafts.readDraft(scope), 'Hello again')
    assert.deepEqual(JSON.parse(await drafts.readParts(scope)), {
        files: [{ id: 'file-2', name: 'later.txt', size: 2 }],
        quote: { id: 'quote-2', text: 'Changed' },
    })
})

test('drafts and uploaded references survive a restart and stay inside one scope', async () => {
    const store = recordingStore()
    const local = createLocalStore(store)
    const scope = { origin: 'http://127.0.0.1:9', userId: 'user-1', spaceId: 'space-a', threadId: 'thread-1' }
    const drafts = createConversationDraft({
        read: (held, kind) => local.read(held, kind),
        write: (held, kind, text) => local.write(held, kind, text),
    })
    await drafts.writeDraft(scope, draftText)
    await drafts.addFile(scope, { id: 'file-1', name: 'notes.txt', size: 4 })
    await drafts.addFile(scope, { id: 'file-1', name: 'notes.txt', size: 4 })
    const restarted = createConversationDraft({
        read: (held, kind) => local.read(held, kind),
        write: (held, kind, text) => local.write(held, kind, text),
    })
    assert.equal(await restarted.readDraft(scope), draftText)
    assert.equal(JSON.parse(await restarted.readParts(scope)).files.length, 1)
    assert.equal(
        await local.read({ origin: 'http://127.0.0.1:9', userId: 'user-1', spaceId: 'space-b', threadId: 'thread-1' }, 'draft'),
        null,
    )
    const stored = [...store.values.values()].join('\n')
    assert.equal(stored.includes('notes.txt'), true)
    assert.equal(stored.includes('"bytes"'), false)
})

test('browser drafts stay in the page store and never enter localStorage', async () => {
    const session = memoryStorage()
    const local = memoryStorage()
    const previousSession = globalThis.sessionStorage
    const previousLocal = globalThis.localStorage
    globalThis.sessionStorage = session
    globalThis.localStorage = local
    try {
        const store = browserDraftStore()
        await store.set('drover.local.v1:https://example.test:user:space:thread:draft', draftText)
        assert.equal(session.map.get('drover.local.v1:https://example.test:user:space:thread:draft'), draftText)
        assert.equal(local.map.size, 0)
        await store.remove('drover.local.v1:https://example.test:user:space:thread:draft')
        assert.equal(session.map.size, 0)
    } finally {
        globalThis.sessionStorage = previousSession
        globalThis.localStorage = previousLocal
    }
})

test('an interrupted send is recovered once, and a later identical send still posts', async () => {
    const posts = []
    let history = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname === '/api/spaces/space-a/threads/thread-1' && req.method === 'GET') {
            send(res, 200, thread())
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            send(res, 200, { hasEarlier: false, messages: history })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            const payload = await body(req)
            posts.push(payload)
            const stored = wireMessage('message-' + posts.length, payload.text ?? '')
            history = [...history, stored]
            if (posts.length === 1) {
                send(res, 500, { title: 'The answer was lost.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, { message: stored, run: { id: 'run-' + posts.length } })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store, fetch })
    const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await request('saveDraft', { ...scope, text: 'Hello' })
        await assert.rejects(request('send', { ...scope, text: 'Hello' }))
        assert.equal(posts.length, 1)
        assert.equal(await request('draft', scope), 'Hello')
        const recovered = await request('send', { ...scope, text: 'Hello' })
        assert.equal(posts.length, 1)
        assert.equal(recovered.message.id, 'message-1')
        assert.equal(await request('draft', scope), null)
        const again = await request('send', { ...scope, text: 'Hello' })
        assert.equal(posts.length, 2)
        assert.equal(again.message.id, 'message-2')
        await request('saveDraft', { ...scope, text: 'Keep me' })
        await request('send', { ...scope, text: 'Hello' })
        assert.equal(await request('draft', scope), 'Keep me')
    } finally {
        await server.close()
    }
})

test('saveParts stores references only, and a finished upload is kept without a later saveParts', async () => {
    const space = '11111111-1111-4111-8111-111111111111'
    const threadId = '22222222-2222-4222-8222-222222222222'
    const fileId = '33333333-3333-4333-8333-333333333333'
    const scopedUser = { ...user, spaces: [{ id: space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' }] }
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, undefined, { cookies: ['XSRF-TOKEN=anti; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, scopedUser, { cookies: ['Session=signed; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === `/api/spaces/${space}/threads/${threadId}/attachment-rules`) {
            send(res, 200, { maxFileBytes: 1024, maxFilesPerMessage: 2, modelReadsImages: true, hasSandbox: true })
            return
        }
        if (url.pathname === `/api/spaces/${space}/threads/${threadId}/files` && req.method === 'POST') {
            send(res, 201, { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: 3 })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = recordingStore()
    const request = createApiTransport({
        mode: 'device',
        store,
        fetch,
        files: {
            async pick() {
                return bytesHandle({ localId: 'pick-1', name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]), contentType: 'text/plain' })
            },
        },
    })
    const scope = { account: user.email, space, thread: threadId }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await request('saveParts', {
            ...scope,
            text: JSON.stringify({
                files: [{ id: fileId, name: 'notes.txt', size: 3, bytes: [1, 2, 3], base64: 'AQID' }],
            }),
        })
        const saved = await request('parts', scope)
        assert.equal(saved.includes('AQID'), false)
        assert.equal(saved.includes('"bytes"'), false)
        await request('saveParts', { ...scope, text: '' })
        await request('attach', { ...scope, count: 0 })
        const restored = JSON.parse(await request('parts', scope))
        assert.equal(restored.files[0].id, fileId)
        assert.equal(JSON.stringify([...store.values.values()]).includes('AQID'), false)
    } finally {
        await server.close()
    }
})

test('sign-out clears drafts, parts, and pending sends for that account', async () => {
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname === '/api/sign-out') {
            send(res, 204, undefined)
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = recordingStore()
    const request = createApiTransport({ mode: 'device', store, fetch })
    const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await request('saveDraft', { ...scope, text: draftText })
        await request('saveParts', {
            ...scope,
            text: JSON.stringify({ files: [{ id: 'file-1', name: 'notes.txt', size: 4 }] }),
        })
        const draftKey = localKey(
            { origin: server.origin, userId: user.userId, spaceId: 'space-a', threadId: 'thread-1' },
            'draft',
        )
        assert.equal(store.values.get(draftKey), draftText)
        await request('logout')
        assert.equal(store.values.get(draftKey), undefined)
        assert.equal([...store.values.values()].includes(draftText), false)
        await request('login', { address: server.origin, email: otherUser.email, password })
        assert.equal(await request('draft', { account: otherUser.email, space: 'space-a', thread: 'thread-1' }), null)
    } finally {
        await server.close()
    }
})

test('a queued send stays on the original space and does not post after a switch', async () => {
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    const posts = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname.endsWith('/messages') && req.method === 'POST') {
            const payload = await body(req)
            posts.push({ path: url.pathname, text: payload.text })
            if (posts.length === 1) await gate
            send(res, 200, {
                message: wireMessage('message-' + posts.length, payload.text ?? ''),
                run: { id: 'run-1', threadId: 'thread-1' },
            })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const client = createDroverClient({ mode: 'device', store: recordingStore(), fetch })
    try {
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, 'space-a')
        const first = client.sendMessage('thread-1', { text: 'One' })
        await waitFor(() => posts.length === 1)
        const second = client.sendMessage('thread-1', { text: 'Two' })
        client.useSpace(user.email, 'space-b')
        release()
        await assert.rejects(first, /session changed/)
        await assert.rejects(second, /session changed/)
        assert.deepEqual(
            posts.map((item) => item.path),
            ['/api/spaces/space-a/threads/thread-1/messages'],
        )
    } finally {
        await server.close()
    }
})

test('logout during a queued send does not post again or restore drafts', async () => {
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    const posts = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname === '/api/sign-out') {
            send(res, 204, undefined)
            return
        }
        if (url.pathname.endsWith('/messages') && req.method === 'POST') {
            const payload = await body(req)
            posts.push(payload.text)
            if (posts.length === 1) await gate
            send(res, 200, {
                message: wireMessage('message-' + posts.length, payload.text ?? ''),
                run: { id: 'run-1', threadId: 'thread-1' },
            })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = recordingStore()
    const client = createDroverClient({ mode: 'device', store, fetch })
    try {
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, 'space-a')
        await client.writeLocal('thread-1', 'draft', 'Keep me')
        const first = client.sendMessage('thread-1', { text: 'One' })
        await waitFor(() => posts.length === 1)
        const second = client.sendMessage('thread-1', { text: 'Two' })
        const outing = client.signOut()
        await waitFor(() => client.chosenSpace() == null)
        release()
        await assert.rejects(first, /session changed|another account|Sign in|Choose an account/)
        await assert.rejects(second, /session changed|another account|Sign in|Choose an account/)
        await outing
        assert.deepEqual(posts, ['One'])
        assert.equal([...store.values.values()].includes('Keep me'), false)
        await client.signIn(user.email, password)
        client.useSpace(user.email, 'space-a')
        await client.writeLocal('thread-1', 'draft', 'After login')
        assert.equal(await client.readLocal('thread-1', 'draft'), 'After login')
    } finally {
        await server.close()
    }
})

test('a send that waits on storage does not write or post after the space changes', async () => {
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    let blocked = false
    const posts = []
    const values = new Map()
    const store = {
        values,
        get: async (key) => (values.has(key) ? values.get(key) : null),
        set: async (key, value) => {
            if (key.endsWith(':send')) {
                blocked = true
                await gate
            }
            values.set(key, value)
        },
        remove: async (key) => {
            values.delete(key)
        },
    }
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname.endsWith('/messages') && req.method === 'POST') {
            posts.push(url.pathname)
            send(res, 200, {
                message: wireMessage('message-1', 'Hello'),
                run: { id: 'run-1', threadId: 'thread-1' },
            })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const client = createDroverClient({ mode: 'device', store, fetch })
    try {
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, 'space-a')
        const sendingNow = client.sendMessage('thread-1', { text: 'Hello' })
        await waitFor(() => blocked)
        client.useSpace(user.email, 'space-b')
        release()
        await assert.rejects(sendingNow, /session changed/)
        assert.deepEqual(posts, [])
        assert.equal(
            [...values.keys()].some((key) => key.includes(encodeURIComponent('space-b'))),
            false,
        )
    } finally {
        await server.close()
    }
})

test('an upload that finishes after a space switch does not write into the new scope', async () => {
    const space = '11111111-1111-4111-8111-111111111111'
    const other = '44444444-4444-4444-8444-444444444444'
    const threadId = '22222222-2222-4222-8222-222222222222'
    const fileId = '33333333-3333-4333-8333-333333333333'
    const scopedUser = {
        ...user,
        spaces: [
            { id: space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
            { id: other, kind: 'team', name: 'Beta', slug: 'beta', role: 'member' },
        ],
    }
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    let uploading = false
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (url.pathname === '/api/antiforgery') {
            send(res, 204, undefined, { cookies: ['XSRF-TOKEN=anti; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/sign-in') {
            send(res, 200, scopedUser, { cookies: ['Session=signed; Path=/; Secure'] })
            return
        }
        if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
            send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
            return
        }
        if (url.pathname === `/api/spaces/${space}/threads/${threadId}/attachment-rules`) {
            send(res, 200, { maxFileBytes: 1024, maxFilesPerMessage: 2, modelReadsImages: true, hasSandbox: true })
            return
        }
        if (url.pathname === `/api/spaces/${space}/threads/${threadId}/files` && req.method === 'POST') {
            uploading = true
            await gate
            send(res, 201, { id: fileId, name: 'notes.txt', contentType: 'text/plain', kind: 'text', size: 3 })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const store = recordingStore()
    const request = createApiTransport({
        mode: 'device',
        store,
        fetch,
        files: {
            async pick() {
                return bytesHandle({ localId: 'pick-1', name: 'notes.txt', bytes: new Uint8Array([1, 2, 3]), contentType: 'text/plain' })
            },
        },
    })
    try {
        await request('login', { address: server.origin, email: user.email, password })
        const attaching = request('attach', { account: user.email, space, thread: threadId, count: 0 })
        const rejected = assert.rejects(attaching, /session changed|server changed|file was sent/)
        await waitFor(() => uploading)
        await request('bots', { account: user.email, space: other }).catch(() => {})
        release()
        await rejected
        assert.equal(
            [...store.values.keys()].some((key) => key.includes(encodeURIComponent(other))),
            false,
        )
    } finally {
        await server.close()
    }
})

test('a stale local write after logout does not recreate the draft', async () => {
    const local = createLocalStore(recordingStore())
    const scope = { origin: 'http://127.0.0.1:9', userId: 'user-1', spaceId: 'space-a', threadId: 'thread-1' }
    const stamp = local.stamp()
    await local.write(scope, 'draft', draftText, stamp)
    await local.forget(scope.origin, scope.userId)
    await local.write(scope, 'draft', draftText, stamp)
    assert.equal(await local.read(scope, 'draft'), null)
    await local.write(scope, 'draft', 'fresh')
    assert.equal(await local.read(scope, 'draft'), 'fresh')
})

test('an accepted send keeps files, quote, and text added while it was in flight', async () => {
    let release
    const gate = new Promise((resolve) => {
        release = resolve
    })
    let posting = false
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname.endsWith('/messages') && req.method === 'POST') {
            posting = true
            await gate
            send(res, 200, {
                message: wireMessage('message-1', 'Hello'),
                run: { id: 'run-1', threadId: 'thread-1' },
            })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = createApiTransport({ mode: 'device', store: recordingStore(), fetch })
    const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await request('saveDraft', { ...scope, text: 'Hello' })
        const sendingNow = request('send', { ...scope, text: 'Hello' })
        await waitFor(() => posting)
        await request('saveDraft', { ...scope, text: 'Hello again' })
        await request('saveParts', {
            ...scope,
            text: JSON.stringify({
                files: [{ id: 'file-2', name: 'later.txt', size: 2 }],
                quote: { id: 'quote-2', text: 'Changed' },
            }),
        })
        release()
        await sendingNow
        assert.equal(await request('draft', scope), 'Hello again')
        assert.deepEqual(JSON.parse(await request('parts', scope)), {
            files: [{ id: 'file-2', name: 'later.txt', size: 2 }],
            quote: { id: 'quote-2', text: 'Changed' },
        })
    } finally {
        await server.close()
    }
})

test('an identical message from before the send is not treated as a lost reply', async () => {
    const posts = []
    const older = {
        ...wireMessage('message-old', 'Hello'),
        createdAt: new Date(Date.now() - 4 * 60_000).toISOString(),
        runId: 'run-old',
    }
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname === '/api/spaces/space-a/threads/thread-1' && req.method === 'GET') {
            send(res, 200, thread())
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            send(res, 200, { hasEarlier: false, messages: [older] })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            const payload = await body(req)
            posts.push(payload.text)
            if (posts.length === 1) {
                send(res, 500, { title: 'The answer was lost.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, { message: wireMessage('message-new', payload.text ?? ''), run: { id: 'run-2' } })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = createApiTransport({ mode: 'device', store: recordingStore(), fetch })
    const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(request('send', { ...scope, text: 'Hello' }))
        const sent = await request('send', { ...scope, text: 'Hello' })
        assert.equal(posts.length, 2)
        assert.equal(sent.message.id, 'message-new')
    } finally {
        await server.close()
    }
})

test('a failed history read does not post the same send again', async () => {
    const posts = []
    let failHistory = false
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname === '/api/spaces/space-a/threads/thread-1' && req.method === 'GET') {
            if (failHistory) {
                send(res, 500, { title: 'History failed.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, thread())
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            if (failHistory) {
                send(res, 500, { title: 'History failed.' }, { type: 'application/problem+json' })
                return
            }
            send(res, 200, { hasEarlier: false, messages: [] })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            const payload = await body(req)
            posts.push(payload.text)
            failHistory = true
            send(res, 500, { title: 'The answer was lost.' }, { type: 'application/problem+json' })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = createApiTransport({ mode: 'device', store: recordingStore(), fetch })
    const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(request('send', { ...scope, text: 'Hello' }))
        await assert.rejects(request('send', { ...scope, text: 'Hello' }), /Reload the conversation/)
        assert.equal(posts.length, 1)
    } finally {
        await server.close()
    }
})

test('recovery does not borrow an unrelated active run', async () => {
    const posts = []
    let history = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname === '/api/spaces/space-a/threads/thread-1' && req.method === 'GET') {
            send(res, 200, { ...thread(), activeRunId: 'run-unrelated' })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages/page') {
            send(res, 200, { hasEarlier: false, messages: history })
            return
        }
        if (url.pathname === '/api/spaces/space-a/threads/thread-1/messages' && req.method === 'POST') {
            const payload = await body(req)
            posts.push(payload.text)
            history = [{ ...wireMessage('message-1', payload.text ?? ''), runId: null }]
            send(res, 500, { title: 'The answer was lost.' }, { type: 'application/problem+json' })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const request = createApiTransport({ mode: 'device', store: recordingStore(), fetch })
    const scope = { account: user.email, space: 'space-a', thread: 'thread-1' }
    try {
        await request('login', { address: server.origin, email: user.email, password })
        await assert.rejects(request('send', { ...scope, text: 'Hello' }))
        await assert.rejects(request('send', { ...scope, text: 'Hello' }), /Reload the conversation/)
        assert.equal(posts.length, 1)
    } finally {
        await server.close()
    }
})

test('a silent run stream reconnects with the last cursor and does not repeat events', async () => {
    let streams = 0
    const seen = []
    const waits = []
    const end = await followRun({
        rootRunId: 'run-1',
        afterSeq: 0,
        signal: new AbortController().signal,
        idleMs: 40,
        sleep: async (ms) => {
            waits.push(ms)
        },
        async open(lastSeq) {
            streams += 1
            seen.push(lastSeq)
            if (streams === 1) {
                return sseResponse([frame(1, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'Hel' })], {
                    hang: true,
                })
            }
            return sseResponse([
                frame(1, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'XXX' }),
                frame(2, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'lo' }),
                frame(3, 'run.completed', { status: 'completed' }),
            ])
        },
        readRun: async () => ({ status: 'running', lastEventSeq: 1 }),
        onEvent: (event) => seen.push(event.seq),
        onConnection: () => {},
    })
    assert.equal(end.status, 'completed')
    assert.equal(streams, 2)
    assert.deepEqual(
        seen.filter((item) => typeof item === 'number' && item < 10),
        [0, 1, 1, 2, 3],
    )
    assert.deepEqual(waits, [500])
})

test('a stream that closes with nothing new ends when the run itself has ended', async () => {
    for (const status of ['completed', 'failed', 'cancelled']) {
        let streams = 0
        const end = await followRun({
            rootRunId: 'run-1',
            afterSeq: 3,
            signal: new AbortController().signal,
            sleep: async () => {
                throw new Error('A finished run must not reconnect.')
            },
            async open() {
                streams += 1
                return sseResponse([])
            },
            readRun: async () => ({ status, lastEventSeq: 3, reason: 'Why.' }),
            onEvent: () => {},
            onConnection: () => {},
        })
        assert.deepEqual(end, { status, reason: 'Why.' })
        assert.equal(streams, 1)
    }
})

test('watching the same run again continues from the held cursor', async () => {
    let streams = 0
    const cursors = []
    const server = await listen(async (req, res) => {
        const url = new URL(req.url, 'http://127.0.0.1')
        if (await auth(req, res, url)) return
        if (url.pathname.endsWith('/events')) {
            streams += 1
            cursors.push(req.headers['last-event-id'])
            res.writeHead(200, { 'content-type': 'text/event-stream' })
            if (streams === 1) {
                res.write(frame(1, 'run.started', { status: 'running' }, 'run-1'))
                res.write(frame(2, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'Hel' }, 'run-1'))
                return
            }
            res.write(frame(2, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'XXX' }, 'run-1'))
            res.write(frame(3, 'message.delta', { messageId: 'm', partIndex: 0, kind: 'text', text: 'lo' }, 'run-1'))
            res.write(frame(4, 'run.completed', { status: 'completed' }, 'run-1'))
            res.end()
            return
        }
        if (url.pathname.endsWith('/run-1') && req.method === 'GET') {
            send(res, 200, { status: 'running', lastEventSeq: 2 })
            return
        }
        send(res, 404, { title: 'Missing.' }, { type: 'application/problem+json' })
    })
    const client = createDroverClient({
        mode: 'device',
        store: memoryStore(),
        fetch,
        sleep: async () => {},
        idleMs: 5_000,
    })
    try {
        client.bind(server.origin)
        await client.signIn(user.email, password)
        client.useSpace(user.email, 'space-a')
        const first = new AbortController()
        const firstWatch = client.watchRun('run-1', first.signal, () => {})
        await waitFor(() => streams === 1)
        await new Promise((resolve) => setTimeout(resolve, 80))
        first.abort()
        await firstWatch.catch(() => {})
        const activities = []
        const end = await client.watchRun('run-1', new AbortController().signal, (activity) => activities.push(activity))
        assert.equal(end.status, 'completed')
        assert.deepEqual(cursors, ['0', '2'])
        assert.equal(activities[0].text, 'Hel')
        assert.equal(activities.some((activity) => activity.text === 'Hello'), true)
        assert.equal(activities.some((activity) => activity.text.includes('XXX') || activity.text === 'HelHel'), false)
    } finally {
        await server.close()
    }
})

function message(id, text, createdAt, files, quote) {
    return {
        id,
        role: 'user',
        createdAt,
        text,
        files: files.map((file) => ({ id: file, name: file, size: 1, contentType: 'text/plain', kind: 'text' })),
        pending: false,
        owned: true,
        quote: quote ? { id: quote } : undefined,
        runId: 'run-1',
        tools: [],
    }
}

function wireMessage(id, text) {
    return {
        id,
        role: 'user',
        position: null,
        threadId: 'thread-1',
        runId: 'run-1',
        parts: [{ kind: 'text', text }],
        createdAt: new Date().toISOString(),
        authorUserId: user.userId,
    }
}

function thread() {
    return {
        id: 'thread-1',
        botId: 'bot-1',
        title: 'Notes',
        isShared: false,
        isMain: true,
        lastActivityAt: '2026-12-18T15:05:00.000Z',
        activeRunId: 'run-1',
    }
}

function frame(seq, type, data, runId = 'run-1') {
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify({ seq, runId, type, data: JSON.stringify(data) })}\n\n`
}

function sseResponse(frames, { hang = false } = {}) {
    const encoder = new TextEncoder()
    let index = 0
    return {
        ok: true,
        status: 200,
        type: 'basic',
        headers: { get: () => 'text/event-stream' },
        text: async () => '',
        body: {
            getReader() {
                return {
                    async read() {
                        if (index < frames.length) {
                            const value = encoder.encode(frames[index])
                            index += 1
                            return { done: false, value }
                        }
                        if (hang) await new Promise(() => {})
                        return { done: true }
                    },
                    async cancel() {},
                }
            },
        },
    }
}

async function auth(req, res, url) {
    if (url.pathname === '/api/antiforgery') {
        send(res, 204, undefined, { cookies: ['XSRF-TOKEN=anti; Path=/; Secure'] })
        return true
    }
    if (url.pathname === '/api/sign-in') {
        const payload = await body(req)
        send(res, 200, payload.email === otherUser.email ? otherUser : user, { cookies: ['Session=signed; Path=/; Secure'] })
        return true
    }
    if (url.pathname === '/api/native/session' || url.pathname === '/api/native/refresh') {
        send(res, 200, { accessToken: 'access-1', refreshToken: 'refresh-1', expiresIn: 600 })
        return true
    }
    if (url.pathname === '/api/session') {
        send(res, 200, user)
        return true
    }
    return false
}

async function listen(handler) {
    const server = http.createServer((req, res) => {
        Promise.resolve(handler(req, res)).catch((error) => {
            if (!res.headersSent) res.writeHead(500, { 'content-type': 'text/plain' })
            res.end(String(error))
        })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        origin,
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

function body(req) {
    return new Promise((resolve, reject) => {
        const chunks = []
        req.on('data', (chunk) => chunks.push(chunk))
        req.on('end', () => {
            const text = Buffer.concat(chunks).toString()
            resolve(text ? JSON.parse(text) : undefined)
        })
        req.on('error', reject)
    })
}

function send(res, status, value, { type = 'application/json', cookies = [] } = {}) {
    res.writeHead(status, { 'content-type': type, 'set-cookie': cookies })
    res.end(typeof value === 'string' ? value : value === undefined ? '' : JSON.stringify(value))
}

function recordingStore() {
    const values = new Map()
    return {
        values,
        get: async (key) => (values.has(key) ? values.get(key) : null),
        set: async (key, value) => {
            values.set(key, value)
        },
        remove: async (key) => {
            values.delete(key)
        },
    }
}

function memoryStorage() {
    const map = new Map()
    return {
        map,
        getItem: (key) => (map.has(key) ? map.get(key) : null),
        setItem: (key, value) => {
            map.set(key, String(value))
        },
        removeItem: (key) => {
            map.delete(key)
        },
    }
}

async function waitFor(test) {
    for (let attempt = 0; attempt < 50; attempt += 1) {
        if (test()) return
        await new Promise((resolve) => setTimeout(resolve, 10))
    }
    throw new Error('The wait ran out.')
}
