import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import test from 'node:test'
import { createApiTransport } from '../src/actions.ts'
import {
    draftChanged, draftReady, fieldProblem, readFileStorage, storageBody, storageDraft, withoutCredentials,
} from '../src/fileStorage.ts'
import { handleFileStorage, StorageProblem } from '../src/fileStorageHandlers.ts'
import { ApiError } from '../src/http.ts'
import { destinations } from '../src/jumpSearch.ts'
import { readScreen, settingsPath } from '../src/screenRoutes.ts'

const spaceId = randomUUID(), other = randomUUID()
const path = `/api/spaces/${spaceId}/file-storage`
const empty = { bucket: '', region: '', account: '', container: '', endpoint: '', username: '' }
const local = { kind: 'local', ...empty }
const secret = randomBytes(24).toString('base64')
const drafts = {
    local: { kind: 'local' },
    s3: { kind: 's3', bucket: 'sample-files', region: 'us-east-1', accessKey: 'SAMPLEKEY', secret },
    azure: { kind: 'azure', account: 'samplefiles', container: 'sample-files', secret },
    webdav: { kind: 'webdav', endpoint: 'https://files.example.com/space/', username: 'sample', secret },
}
// A draft keeps every field, as the screen's does. Only the chosen provider's may leave.
const full = kind => ({ ...storageDraft(undefined, kind), ...drafts.kind, ...drafts[kind] })

test('each provider sends exactly the fields the contract accepts', () => {
    for (const [kind, body] of Object.entries(drafts)) {
        const noise = { ...drafts.s3, ...drafts.webdav, ...drafts.azure, ...body, extra: 'no' }
        assert.deepEqual(storageBody(noise), body, kind)
        assert.ok(draftReady(full(kind)), kind)
    }
    assert.throws(() => storageBody({ ...drafts.s3, secret: ' ' }), /Fill in/)
    assert.throws(() => storageBody({ ...drafts.s3, accessKey: undefined }), /Fill in/)
})

test('field checks follow the server and an empty field is only unfinished', () => {
    const bad = [
        ['s3', 'bucket', 'ab'], ['s3', 'bucket', 'a..b'], ['s3', 'bucket', '10.0.0.1'], ['s3', 'bucket', 'Sample'],
        ['s3', 'region', 'useast1'], ['s3', 'accessKey', 'a b'], ['azure', 'account', 'Sample'],
        ['azure', 'container', 'a--b'], ['azure', 'secret', 'not base64!'], ['azure', 'secret', 'abc'],
        ['webdav', 'endpoint', 'http://files.example.com'], ['webdav', 'endpoint', 'https://a:b@files.example.com'],
        ['webdav', 'endpoint', 'https://files.example.com/?x=1'], ['webdav', 'endpoint', 'https://files.example.com/#x'],
        ['webdav', 'username', 'a:b'],
    ]
    for (const [kind, field, value] of bad) {
        assert.ok(fieldProblem(kind, field, value), `${kind} ${field} ${value}`)
        assert.equal(draftReady({ ...full(kind), [field]: value }), false)
    }
    assert.equal(fieldProblem('s3', 'bucket', ''), undefined)
    assert.equal(draftReady(storageDraft(undefined, 's3')), false)
    assert.ok(draftReady(storageDraft(undefined)))
})

test('a draft never starts with a credential, and another provider starts empty', () => {
    const saved = { ...local, kind: 'webdav', endpoint: drafts.webdav.endpoint, username: 'sample' }
    const draft = storageDraft(saved)
    assert.deepEqual([draft.endpoint, draft.accessKey, draft.secret], [saved.endpoint, '', ''])
    assert.equal(storageDraft(saved, 's3').username, '')
    assert.equal(draftChanged(draft, saved), false)
    assert.equal(draftChanged({ ...draft, secret }, saved), true)
    assert.deepEqual(withoutCredentials({ ...draft, accessKey: 'a', secret }), draft)
})

test('only public fields are read from an answer', () => {
    assert.deepEqual(readFileStorage({ ...local, secret, spaceKey: 'x' }), local)
    for (const wrong of [null, [], {}, { ...local, kind: 'gcs' }, { ...local, region: 1 }]) {
        assert.throws(() => readFileStorage(wrong), /could not be read/)
    }
})

test('test and save go to their own addresses with the chosen fields', async () => {
    const calls = []
    const http = {
        spaceId,
        request: async (...call) => {
            calls.push(call)
            return call[0] === 'POST' ? { status: 204 } : { status: 200, value: local }
        },
    }
    assert.deepEqual(await handleFileStorage(http, 'fileStorage'), local)
    assert.equal(await handleFileStorage(http, 'testFileStorage', { storage: full('s3') }), undefined)
    await handleFileStorage(http, 'saveFileStorage', { storage: full('local') })
    assert.deepEqual(calls, [
        ['GET', path, undefined], ['POST', path + '/test', drafts.s3], ['PUT', path, { kind: 'local' }],
    ])
    await assert.rejects(handleFileStorage({ ...http, spaceId: '' }, 'fileStorage'), /Choose a space/)
})

test('a failure says fixed words and repeats nothing from the request or the server', async () => {
    const words = { 400: /didn’t accept/, 401: /session ended. Sign in again/, 403: /owners and admins/, 429: /refused the save/, 503: /Couldn’t confirm/, 500: /Couldn’t confirm/ }
    for (const [status, expected] of Object.entries(words)) {
        for (const request of [
            async () => { throw new ApiError(Number(status), 'echo ' + secret) },
            async () => ({ status: Number(status), value: { title: secret } }),
        ]) {
            const error = await handleFileStorage({ spaceId, request }, 'saveFileStorage', { storage: full('s3') })
                .catch(reason => reason)
            assert.ok(error instanceof StorageProblem)
            assert.equal(error.status, Number(status))
            assert.equal(error.unconfirmed, Number(status) >= 500)
            assert.match(error.message, expected)
            assert.ok(!JSON.stringify([error.message, error.stack, { ...error }]).includes(secret))
        }
    }
    const offline = { spaceId, request: async () => { throw new TypeError(secret) } }
    await assert.rejects(handleFileStorage(offline, 'testFileStorage', { storage: full('s3') }), error =>
        error.status === 0 && /finish the test/.test(error.message) && !error.message.includes(secret))
})

test('the transport keeps a storage request in the space it was typed in', async () => {
    const seen = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: async (url, init) => {
            const route = new URL(url).pathname
            if (route === '/api/antiforgery') return Response.json({})
            if (route === '/api/sign-in') {
                return Response.json({
                    userId: 'owner', email: 'owner@example.com', displayName: 'Owner',
                    spaces: [spaceId, other].map(id => ({ id, name: 'Sample', slug: id, kind: 'team', role: 'owner' })),
                })
            }
            seen.push([init.method, route, init.body && JSON.parse(init.body)])
            return route.endsWith('/test') ? new Response(null, { status: 204 }) : Response.json(local)
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'sample-password' })
    const scope = { account: 'owner@example.com', space: spaceId }
    assert.deepEqual(await request('fileStorage', scope), local)
    await request('testFileStorage', { ...scope, storage: full('azure') })
    await request('saveFileStorage', { ...scope, storage: full('webdav') })
    assert.deepEqual(seen, [
        ['GET', path, undefined], ['POST', path + '/test', drafts.azure], ['PUT', path, drafts.webdav],
    ])
    await request('instructions', { ...scope, space: other }).catch(() => {})
    seen.length = 0
    for (const [action, args] of [['fileStorage', {}], ['testFileStorage', { storage: full('s3') }],
        ['saveFileStorage', { storage: full('s3') }]]) {
        await assert.rejects(request(action, { ...scope, ...args }), /another space/)
    }
    assert.deepEqual(seen, [])
})

function transport(role, answer) {
    return createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: async (url, init) => {
            const route = new URL(url).pathname
            if (route === '/api/antiforgery') return Response.json({})
            if (route === '/api/sign-in') {
                const { email } = JSON.parse(init.body)
                return Response.json({
                    userId: email, email, displayName: 'Sample',
                    spaces: [spaceId, other].map(id => ({ id, name: 'Sample', slug: id, kind: 'team', role })),
                })
            }
            return answer(init.method, route)
        },
    })
}
const signIn = (request, email) =>
    request('login', { address: 'https://example.com', email, password: 'sample-password' })

test('an admin saves Azure and WebDAV storage', async () => {
    const seen = []
    const request = transport('admin', method => {
        seen.push(method)
        return method === 'POST' ? new Response(null, { status: 204 }) : Response.json(local)
    })
    await signIn(request, 'admin@example.com')
    const scope = { account: 'admin@example.com', space: spaceId }
    for (const kind of ['azure', 'webdav']) {
        await request('testFileStorage', { ...scope, storage: full(kind) })
        await request('saveFileStorage', { ...scope, storage: full(kind) })
    }
    assert.deepEqual(seen, ['POST', 'PUT', 'POST', 'PUT'])
})

for (const [change, switchTo] of [
    ['another person signs in', request => signIn(request, 'second@example.com')],
    ['the space changes',
        request => request('instructions', { account: 'owner@example.com', space: other }).catch(() => {})],
]) {
    test(`a late storage answer is dropped when ${change}`, async () => {
        for (const status of [200, 503]) {
            const sent = Promise.withResolvers(), held = Promise.withResolvers()
            const request = transport('owner', method => {
                if (method !== 'PUT') return Response.json(local)
                sent.resolve()
                return held.promise
            })
            await signIn(request, 'owner@example.com')
            const late = request('saveFileStorage',
                { account: 'owner@example.com', space: spaceId, storage: full('s3') })
            const refused = assert.rejects(late, /session changed|another space/)
            await sent.promise
            await switchTo(request)
            held.resolve(Response.json(local, { status }))
            await refused
        }
    })
}

test('Storage has its own address and only a manager finds it by jumping', () => {
    assert.equal(settingsPath('storage'), '/settings/storage')
    assert.deepEqual(readScreen('/settings/storage'), { tab: 'Settings', panel: 'storage' })
    const found = manage => destinations([], [], manage).some(row => row.key === 'setting:storage')
    assert.equal(found(true), true)
    assert.equal(found(false), false)
})
