import { implementedActions, createApiTransport } from '../src/actions.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
import { ApiError } from '../src/http.ts'
import {
    MemoryProblem,
    botIdOf,
    forgetTextOf,
    noteIdOf,
    noteTextOf,
    readMemory,
    readNote,
    readReceipt,
    undoOf,
} from '../src/memory.ts'
import { handleMemory, memoryActions } from '../src/memoryHandlers.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    note: '14141414-1414-4141-8141-141414141414',
    otherNote: '15151515-1515-4151-8151-151515151515',
    thread: '16161616-1616-4161-8161-161616161616',
    message: '17171717-1717-4171-8171-171717171717',
    space: '99999999-9999-4999-8999-999999999999',
    otherSpace: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
}

function memory(overrides = {}) {
    return {
        enabled: true,
        nearlyFull: false,
        notes: [note()],
        ...overrides,
    }
}

function note(overrides = {}) {
    return {
        id: ids.note,
        text: 'Prefers tea.',
        writtenBy: 'bot',
        changedAt: '2026-12-18T12:00:00Z',
        origin: { threadId: ids.thread, messageId: ids.message, isMain: true },
        ...overrides,
    }
}

function receipt(overrides = {}) {
    return {
        id: ids.note,
        undo: 'sealed-undo-token',
        undoUntil: '2026-12-18T12:10:00Z',
        ...overrides,
    }
}

function ownerSession(role = 'member') {
    return {
        userId: 'owner',
        email: 'owner@example.com',
        displayName: 'Owner',
        spaces: [
            { id: ids.space, name: 'Sample', slug: 'sample', kind: 'team', role },
            { id: ids.otherSpace, name: 'Other', slug: 'other', kind: 'team', role: 'admin' },
        ],
    }
}

function problem(status, title) {
    return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
}

async function signedIn(fetchImpl, extras = {}) {
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: fetchImpl,
        ...extras,
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return request
}

function client(respond) {
    const calls = []
    return {
        calls,
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return respond({ method, path, body, calls })
        },
    }
}

test('memory projections keep the Memory screen shapes', () => {
    assert.equal(botIdOf({ bot: ids.bot }), ids.bot)
    assert.equal(noteIdOf({ note: ids.note }), ids.note)
    assert.equal(noteTextOf({ text: '  Prefers tea  ' }), '  Prefers tea  ')
    assert.equal(forgetTextOf({ text: 'Prefers tea.' }), 'Prefers tea.')
    assert.equal(undoOf({ undo: 'sealed-undo-token' }), 'sealed-undo-token')
    const listed = readMemory(memory())
    assert.equal(listed.enabled, true)
    assert.equal(listed.nearlyFull, false)
    assert.deepEqual(listed.notes[0], {
        id: ids.note,
        text: 'Prefers tea.',
        writtenBy: 'bot',
        changedAt: '2026-12-18T12:00:00Z',
        origin: { threadId: ids.thread, messageId: ids.message },
    })
    assert.equal('isMain' in listed.notes[0].origin, false)
    const person = readNote(note({ writtenBy: 'person', origin: null }))
    assert.equal(person.writtenBy, 'person')
    assert.equal(person.origin, undefined)
    assert.deepEqual(readReceipt(receipt()), receipt())
    const off = readMemory(memory({ enabled: false, notes: [note({ origin: null })] }))
    assert.equal(off.enabled, false)
    assert.equal(off.notes.length, 1)
})

test('handlers list, add, change, forget, and restore notes on v1 paths', async () => {
    const http = client(async ({ method, path, body }) => {
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory` && method === 'GET') {
            return { status: 200, value: memory() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes` && method === 'POST') {
            assert.deepEqual(body, { text: 'Starts work at nine.' })
            return { status: 201, value: note({ id: ids.otherNote, text: 'Starts work at nine.', writtenBy: 'person', origin: null }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}` && method === 'PUT') {
            assert.deepEqual(body, { text: 'Prefers green tea.' })
            return { status: 200, value: note({ text: 'Prefers green tea.', writtenBy: 'person', origin: null }) }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}/forget` && method === 'POST') {
            assert.deepEqual(body, { text: 'Prefers tea.' })
            return { status: 200, value: receipt() }
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/restore` && method === 'POST') {
            assert.deepEqual(body, { undo: 'sealed-undo-token' })
            return { status: 200, value: note() }
        }
        throw new Error(`unexpected ${method} ${path}`)
    })
    const listed = await handleMemory(http, 'memory', { bot: ids.bot })
    assert.equal(listed.notes[0].origin.threadId, ids.thread)
    const added = await handleMemory(http, 'addNote', { bot: ids.bot, text: 'Starts work at nine.' })
    assert.equal(added.id, ids.otherNote)
    assert.equal(added.writtenBy, 'person')
    const changed = await handleMemory(http, 'changeNote', { bot: ids.bot, note: ids.note, text: 'Prefers green tea.' })
    assert.equal(changed.text, 'Prefers green tea.')
    const forgotten = await handleMemory(http, 'forgetNote', { bot: ids.bot, note: ids.note, text: 'Prefers tea.' })
    assert.equal(forgotten.undo, 'sealed-undo-token')
    const restored = await handleMemory(http, 'restoreNote', { bot: ids.bot, undo: 'sealed-undo-token' })
    assert.equal(restored.id, ids.note)
    assert.deepEqual(
        http.calls.map((call) => `${call.method} ${call.path}`),
        [
            `GET /api/spaces/${ids.space}/bots/${ids.bot}/memory`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/memory/notes`,
            `PUT /api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}/forget`,
            `POST /api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/restore`,
        ],
    )
})

test('keeping a bot private is sent as chosen, and an older server offers no choice', async () => {
    const http = client(async () => ({ status: 204, value: undefined }))
    await handleMemory(http, 'keepBotPrivate', { bot: ids.bot, private: true, removeShared: true })
    await handleMemory(http, 'keepBotPrivate', { bot: ids.bot, private: false })
    const path = `/api/spaces/${ids.space}/bots/${ids.bot}/memory/private`
    assert.deepEqual(http.calls, [
        { method: 'PUT', path, body: { private: true, removeShared: true } },
        { method: 'PUT', path, body: { private: false, removeShared: false } },
    ])
    const lead = client(async () => { throw new ApiError(409, 'This is your lead bot.') })
    await assert.rejects(handleMemory(lead, 'keepBotPrivate', { bot: ids.bot, private: true }), /lead bot/)
    assert.equal(readMemory(memory({ keptPrivate: true })).keptPrivate, true)
    assert.equal('keptPrivate' in readMemory(memory()), false)
})

test('the transport maps Memory screen actions through the chosen space', async () => {
    for (const action of memoryActions) {
        assert.ok(implementedActions.includes(action))
    }
    const scope = { account: 'owner@example.com', space: ids.space }
    const seen = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        seen.push(`${init.method} ${path}`)
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory` && init.method === 'GET') {
            return Response.json(memory())
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes` && init.method === 'POST') {
            assert.equal(JSON.parse(init.body).text, 'Starts work at nine.')
            return Response.json(note({ id: ids.otherNote, text: 'Starts work at nine.', writtenBy: 'person', origin: null }), {
                status: 201,
            })
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}` && init.method === 'PUT') {
            return Response.json(note({ text: 'Prefers green tea.', writtenBy: 'person', origin: null }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}/forget` && init.method === 'POST') {
            assert.equal(JSON.parse(init.body).text, 'Prefers tea.')
            return Response.json(receipt())
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/restore` && init.method === 'POST') {
            assert.equal(JSON.parse(init.body).undo, 'sealed-undo-token')
            return Response.json(note())
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('memory', { ...scope, bot: ids.bot })
    assert.equal(listed.enabled, true)
    assert.equal(listed.notes[0].writtenBy, 'bot')
    const added = await request('addNote', { ...scope, bot: ids.bot, text: 'Starts work at nine.' })
    assert.equal(added.text, 'Starts work at nine.')
    const changed = await request('changeNote', { ...scope, bot: ids.bot, note: ids.note, text: 'Prefers green tea.' })
    assert.equal(changed.text, 'Prefers green tea.')
    const forgotten = await request('forgetNote', { ...scope, bot: ids.bot, note: ids.note, text: 'Prefers tea.' })
    assert.equal(forgotten.id, ids.note)
    assert.equal(forgotten.undoUntil, '2026-12-18T12:10:00Z')
    const restored = await request('restoreNote', { ...scope, bot: ids.bot, undo: forgotten.undo })
    assert.equal(restored.origin.messageId, ids.message)
    assert.ok(seen.every((entry) => !entry.includes(ids.otherSpace)))
})

test('tenant switching keeps memory notes inside the chosen space', async () => {
    const scope = { account: 'owner@example.com', space: ids.space }
    const other = { account: 'owner@example.com', space: ids.otherSpace }
    let release
    const held = new Promise((resolve) => {
        release = resolve
    })
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory`) {
            await held
            return Response.json(memory())
        }
        if (path === `/api/spaces/${ids.otherSpace}/bots/${ids.bot}/memory`) {
            return Response.json(memory({ notes: [note({ text: 'Other space note.', origin: null })] }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('memory', { ...scope, space: 'outside', bot: ids.bot }), /another space/)
    await assert.rejects(request('memory', { ...scope, bot: 'not-a-bot' }), /bot of this space/)
    await assert.rejects(request('changeNote', { ...scope, bot: ids.bot, note: 'not-a-note', text: 'Tea.' }), /note of this bot/)
    const pending = request('memory', { ...scope, bot: ids.bot })
    const switched = request('memory', { ...other, bot: ids.bot })
    release()
    await assert.rejects(pending, /session changed/)
    const listed = await switched
    assert.equal(listed.notes[0].text, 'Other space note.')
})

test('memory off still lists and forgets, and writes keep the server refusal', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const writes = []
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory` && init.method === 'GET') {
            return Response.json(memory({ enabled: false }))
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes` && init.method === 'POST') {
            writes.push(path)
            return problem(400, 'Memory is off for Helper, so it keeps no notes.')
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}` && init.method === 'PUT') {
            writes.push(path)
            return problem(400, 'Memory is off for Helper, so it keeps no notes.')
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/${ids.note}/forget` && init.method === 'POST') {
            return Response.json(receipt())
        }
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory/notes/restore` && init.method === 'POST') {
            return Response.json(note({ origin: null }))
        }
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    const listed = await request('memory', scope)
    assert.equal(listed.enabled, false)
    assert.equal(listed.notes.length, 1)
    await assert.rejects(request('addNote', { ...scope, text: 'Starts at nine.' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        assert.match(error.message, /Memory is off for Helper/)
        return true
    })
    await assert.rejects(request('changeNote', { ...scope, note: ids.note, text: 'Prefers coffee.' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        return true
    })
    const forgotten = await request('forgetNote', { ...scope, note: ids.note, text: 'Prefers tea.' })
    const restored = await request('restoreNote', { ...scope, undo: forgotten.undo })
    assert.equal(restored.text, 'Prefers tea.')
    assert.equal(writes.length, 2)
})

test('another person, a missing bot, a changed note, and a spent undo stay refusals', async () => {
    const scope = { account: 'owner@example.com', space: ids.space, bot: ids.bot }
    const request = await signedIn(async (url, init) => {
        const path = new URL(url).pathname
        if (path === '/api/antiforgery') return Response.json({})
        if (path === '/api/sign-in') return Response.json(ownerSession())
        if (path === `/api/spaces/${ids.space}/bots/${ids.bot}/memory` && init.method === 'GET') {
            return problem(404, 'Not Found')
        }
        if (path.endsWith('/forget')) return problem(409, 'This note has changed since.')
        if (path.endsWith('/restore')) {
            return problem(400, 'This note can no longer be put back. Undo lasts ten minutes; write the note again to keep it.')
        }
        if (path.includes('/notes/')) return problem(404, 'Not Found')
        throw new Error(`unexpected ${init.method} ${path}`)
    })
    await assert.rejects(request('memory', scope), (error) => error instanceof ApiError && error.status === 404)
    await assert.rejects(request('changeNote', { ...scope, note: ids.note, text: 'Prefers coffee.' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 404)
        return true
    })
    await assert.rejects(request('forgetNote', { ...scope, note: ids.note, text: 'Prefers tea.' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 409)
        assert.match(error.message, /changed since/)
        return true
    })
    await assert.rejects(request('restoreNote', { ...scope, undo: 'spent' }), (error) => {
        assert.equal(error instanceof ApiError, true)
        assert.equal(error.status, 400)
        assert.match(error.message, /no longer be put back/)
        return true
    })
})

test('unreadable memory answers fail closed and unknown actions stay unmapped', async () => {
    const http = client(async ({ path }) => {
        if (path.endsWith('/memory')) return { status: 200, value: { enabled: true, notes: [] } }
        if (path.endsWith('/notes')) return { status: 201, value: { id: ids.note } }
        if (path.endsWith('/forget')) return { status: 200, value: { id: ids.note, undo: 'token' } }
        throw new Error(`unexpected ${path}`)
    })
    await assert.rejects(handleMemory(http, 'memory', { bot: ids.bot }), MemoryProblem)
    await assert.rejects(handleMemory(http, 'addNote', { bot: ids.bot, text: 'Tea.' }), MemoryProblem)
    await assert.rejects(handleMemory(http, 'forgetNote', { bot: ids.bot, note: ids.note, text: 'Tea.' }), MemoryProblem)
    await assert.rejects(handleMemory(http, 'addNote', { bot: ids.bot }), /Write the note first/)
    await assert.rejects(handleMemory(http, 'restoreNote', { bot: ids.bot }), /no longer be put back/)
    await assert.rejects(handleMemory(http, 'exchanges', { bot: ids.bot }), /no HTTP mapping/)
    assert.throws(() => readMemory({ enabled: true, nearlyFull: false, notes: [note({ writtenBy: 'admin' })] }), MemoryProblem)
})
