import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { createChatTyping, handleTyping, typingActions } from '../src/chatTyping.ts'
import { defaults } from '../src/typing.ts'
import { memoryStore } from '../src/session.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function ownerSession(userId = 'owner', email = 'owner@example.com') {
    return {
        userId,
        email,
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role: 'member' },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
        ],
    }
}

async function signedIn(fetchImpl, extras = {}) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: fetchImpl,
        ...extras,
    })
    await request('login', {
        address: 'https://example.com',
        email: extras.email ?? 'owner@example.com',
        password: 'secret-password',
    })
    return request
}

test('typing reads and writes the Chat display preferences on this device', async () => {
    for (const action of typingActions) assert.ok(implementedActions.includes(action))
    const store = memoryStore()
    const typing = createChatTyping(store)
    assert.deepEqual(await handleTyping(typing, 'owner'), defaults)
    const saved = await handleTyping(typing, 'owner', { layout: 'Document', busy: 'steer' })
    assert.equal(saved.layout, 'Document')
    assert.equal(saved.busy, 'steer')
    assert.equal(saved.width, 'Standard')
    const again = createChatTyping(store)
    assert.equal((await handleTyping(again, 'owner')).layout, 'Document')
    assert.equal((await handleTyping(again, 'owner')).busy, 'steer')
    assert.equal((await handleTyping(again, 'other')).busy, 'queue')
    assert.equal((await handleTyping(again, 'other')).layout, 'Document')
})

test('the transport keeps typing local and does not call the server', async () => {
    let calls = 0
    const request = await signedIn(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        calls += 1
        throw new Error(`unexpected ${path}`)
    })
    const first = await request('typing')
    assert.deepEqual(first, defaults)
    const next = await request('typing', { width: 'Wide', time: 'Relative' })
    assert.equal(next.width, 'Wide')
    assert.equal(next.time, 'Relative')
    const read = await request('typing', { account: 'owner@example.com', space: ids.space })
    assert.equal(read.width, 'Wide')
    await assert.rejects(request('typing', { layout: 'Poster' }), /message layout/)
    assert.equal(calls, 0)
})

test('typing survives a space change and stays with the signed-in person', async () => {
    const store = memoryStore()
    const request = await signedIn(async (url) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.otherSpace}/threads`) return Response.json([])
        throw new Error(`unexpected ${path}`)
    }, { store })
    await request('typing', { busy: 'steer', scrolling: 'FollowLatest' })
    await request('inbox', { account: 'owner@example.com', space: ids.otherSpace })
    const kept = await request('typing')
    assert.equal(kept.busy, 'steer')
    assert.equal(kept.scrolling, 'FollowLatest')
})

test('tool call details start simple and a person can choose verbose on this device', async () => {
    const store = memoryStore()
    const typing = createChatTyping(store)
    assert.equal((await handleTyping(typing, 'owner')).toolCalls, 'Simple')
    assert.equal((await handleTyping(typing, 'owner', { toolCalls: 'Verbose' })).toolCalls, 'Verbose')
    assert.equal((await handleTyping(createChatTyping(store), 'other')).toolCalls, 'Verbose')
    await assert.rejects(handleTyping(typing, 'owner', { toolCalls: 'Everything' }), /each tool call/)
    assert.equal((await handleTyping(typing, 'owner')).toolCalls, 'Verbose')
})
