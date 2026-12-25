import assert from 'node:assert/strict'
import test from 'node:test'
import { createApiTransport } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { ApiError, TextBody } from '../src/http.ts'
import {
    afterSaving,
    candidatesOf,
    canChoose,
    choose,
    chooseAll,
    chosenLine,
    noteLength,
    rewrite,
    savedLine,
    tooLong,
} from '../src/noteImport.ts'
import { handleSharedMemory } from '../src/sharedMemoryHandlers.ts'

const space = '99999999-9999-4999-8999-999999999999'
const other = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const bot = '11111111-1111-4111-8111-111111111111'
const id = '14141414-1414-4141-8141-141414141414'
const changedAt = '2026-12-18T12:00:00.123456Z'
const base = `/api/spaces/${space}/me/memory`
const saved = (text, more = {}) => ({ id, text, writtenBy: 'person', changedAt, origin: null, ...more })

function client(respond) {
    const calls = []
    return {
        calls,
        spaceId: space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return { status: 200, value: await respond({ method, path, body, calls }) }
        },
    }
}
function picker(name, bytes) {
    let released = 0
    const handle = bytesHandle({ name, bytes })
    return { files: { pick: async () => ({ ...handle, release: () => { released += 1 } }) }, released: () => released }
}
const act = (http, action, args, files) => handleSharedMemory(http, files, action, args)

test('Notes about a person are read, added, changed and removed on their own paths', async () => {
    const http = client(({ method, path }) => method === 'DELETE' ? undefined
        : path === base ? { notes: [saved('Call me Sam.')], used: 12, limit: 8000 } : saved('Call me Sam.'))
    const about = await act(http, 'aboutYou')
    assert.deepEqual([about.used, about.limit, about.notes[0].text], [12, 8000, 'Call me Sam.'])
    await act(http, 'addAboutYou', { text: 'Call me Sam.' })
    await act(http, 'changeAboutYou', { note: id, text: 'Call me Alex.', changedAt })
    await act(http, 'removeAboutYou', { note: id })
    assert.deepEqual(http.calls, [
        { method: 'GET', path: base, body: undefined },
        { method: 'POST', path: base + '/notes', body: { text: 'Call me Sam.' } },
        // The time goes back as it came, with its microseconds.
        { method: 'PUT', path: base + '/notes/' + id, body: { text: 'Call me Alex.', expectedUpdatedAt: changedAt } },
        { method: 'DELETE', path: base + '/notes/' + id, body: undefined },
    ])
    await assert.rejects(act(http, 'changeAboutYou', { note: id, text: 'x' }), /Read the notes again/)
    await assert.rejects(act(http, 'removeAboutYou', { note: '../../x' }), /Choose a note/)
    await assert.rejects(act(client(() => ({ notes: [], used: '1', limit: 2 })), 'aboutYou'), /could not be read/)
})

test('A proposed text goes in the body as text, never in the address', async () => {
    const http = client(() => ({ candidates: [{ text: 'Call me Sam.', fits: true }] }))
    const secret = 'Call me Sam. #?&/ private words'
    assert.deepEqual(await act(http, 'proposeNotes', { target: 'shared', text: secret, markdown: true }),
        { candidates: [{ text: 'Call me Sam.', fits: true }] })
    const [call] = http.calls
    assert.equal(http.calls.length, 1, 'the text is sent once')
    assert.equal(call.path, base + '/import/propose?target=shared')
    assert.ok(call.body instanceof TextBody)
    assert.deepEqual([call.body.text, call.body.type], [secret, 'text/markdown'])
    await act(http, 'proposeNotes', { target: bot, text: secret })
    assert.equal(http.calls[1].path, base + '/import/propose?target=' + bot)
    assert.equal(http.calls[1].body.type, 'text/plain')
    await assert.rejects(act(http, 'proposeNotes', { target: 'shared', text: ' \n ' }), /Paste a text or choose a file/)
    await assert.rejects(act(http, 'proposeNotes', { target: 'everyone', text: 'x' }), /Choose a bot/)
    assert.equal(http.calls.length, 2)
})

test('A candidate that is too long learns by how much', async () => {
    const long = 'word '.repeat(240).trim()
    const candidates = [{ text: 'Short', fits: true }, { text: long, fits: false }]
    const http = client(() => ({ candidates, maxNoteCharacters: 1000 }))
    const proposal = await act(http, 'proposeNotes', { target: 'shared', text: '- Short\n- ' + long })
    assert.equal(http.calls.length, 1)
    assert.equal(proposal.limit, 1000)
    assert.equal(tooLong(candidatesOf(proposal)[1], proposal.limit), 'Too long by 199 characters.')
    const unlimited = await act(client(() => ({ candidates, maxNoteCharacters: null })), 'proposeNotes', { target: 'shared', text: long })
    assert.equal('limit' in unlimited, false)
    await assert.rejects(act(client(() => ({ candidates, maxNoteCharacters: '9' })), 'proposeNotes', { target: 'shared', text: long }), /could not be read/)
})

test('Saving sends exactly the ticked texts and reads what was refused', async () => {
    const http = client(() => ({ saved: [saved('A')], refused: [{ text: 'B', reason: 'Your notes for every bot are full.' }] }))
    const kept = await act(http, 'keepNotes', { target: 'shared', texts: ['A', 'B'] })
    assert.deepEqual(http.calls[0], { method: 'POST', path: base + '/import/save', body: { target: 'shared', texts: ['A', 'B'] } })
    assert.equal(savedLine(kept), '1 saved. 1 did not fit.')
    assert.equal(savedLine({ saved: kept.saved, refused: [] }), '1 saved.')
    await assert.rejects(act(http, 'keepNotes', { target: 'shared', texts: [] }), /Choose at least one note/)
})

test('A chosen file is read as text and let go', async () => {
    const good = picker('about me.MD', new TextEncoder().encode('\uFEFFCall me Sam. Olá.'))
    assert.deepEqual(await act(client(), 'chooseNotesFile', {}, good.files), { text: 'Call me Sam. Olá.', markdown: true })
    assert.equal(good.released(), 1)
    const plain = picker('notes.txt', new TextEncoder().encode('One'))
    assert.equal((await act(client(), 'chooseNotesFile', {}, plain.files)).markdown, false)
    const binary = picker('photo.txt', new Uint8Array([0xff, 0xfe, 0x00, 0xd8]))
    await assert.rejects(act(client(), 'chooseNotesFile', {}, binary.files), /not text that can be read/)
    assert.equal(binary.released(), 1)
    assert.equal(await act(client(), 'chooseNotesFile', {}, { pick: async () => null }), null)
    await assert.rejects(act(client(), 'chooseNotesFile', {}, { pick: async () => ({ problem: 'Too many files.' }) }), /Too many/)
    await assert.rejects(act(client(), 'chooseNotesFile', {}, undefined), /cannot choose a file/)
})

test('Notes are saved through the device, not the server', async () => {
    const http = client(() => assert.fail('no request'))
    const written = []
    await act(http, 'saveNotesFile', { name: 'atlas-notes-2026-12-03.md', text: '# Olá' }, { save: async file => { written.push(file) } })
    assert.equal(written[0].name, 'atlas-notes-2026-12-03.md')
    assert.equal(new TextDecoder().decode(written[0].bytes), '# Olá')
    await assert.rejects(act(http, 'saveNotesFile', { name: 'a.md', text: '#' }, {}), /cannot save files/)
    assert.equal(http.calls.length, 0)
})

test('Nothing is ticked at first, and one that does not fit cannot be ticked until it is shortened', () => {
    let rows = candidatesOf({ candidates: [{ text: 'Call me Sam.', fits: true }, { text: 'x'.repeat(14), fits: false }] })
    assert.equal(rows.some(row => row.chosen), false)
    assert.equal(chosenLine(rows, 7900), '0 chosen, 0 of 7,900 characters')
    rows = chooseAll(rows, true, 13)
    assert.deepEqual(rows.map(row => row.chosen), [true, false])
    rows = choose(rows, 1, true, 13)
    assert.equal(rows[1].chosen, false)
    assert.equal(tooLong(rows[1], 13), 'Too long by 1 character.')
    rows = choose(rewrite(rows, 1, 'x'.repeat(13), 13), 1, true, 13)
    assert.equal(chosenLine(rows, 7900), '2 chosen, 25 of 7,900 characters')
    rows = rewrite(rows, 1, 'x'.repeat(20), 13)
    assert.equal(rows[1].chosen, false, 'made too long again, it is not kept ticked')
    assert.equal(canChoose({ id: 0, text: '  ', chosen: false }), false)
    assert.equal(chooseAll(rows, false, 13).some(row => row.chosen), false)
    assert.equal(noteLength('  two\n  lines '), 9, 'the server keeps a note as one line')
})

test('What was refused stays listed with its reason, and what was saved leaves', () => {
    const rows = [
        { id: 0, text: 'A', chosen: true }, { id: 1, text: 'B  b', chosen: true }, { id: 2, text: 'C', chosen: false },
    ]
    const left = afterSaving(rows, { saved: [], refused: [{ text: 'B b', reason: 'Full.' }] })
    assert.deepEqual(left, [{ id: 1, text: 'B  b', chosen: false, reason: 'Full.' }, { id: 2, text: 'C', chosen: false }])
})

test('Five hundred candidates and one hundred and fifty ticked texts go through whole', async () => {
    const texts = Array.from({ length: 500 }, (_, at) => 'Sample line ' + at)
    const http = client(({ path, body }) => path.endsWith('/save')
        ? { saved: body.texts.map(text => saved(text)), refused: [] }
        : { candidates: texts.map(text => ({ text, fits: true })) })
    let rows = candidatesOf(await act(http, 'proposeNotes', { target: 'shared', text: texts.join('\n') }))
    assert.equal(rows.length, 500)
    for (let at = 0; at < 150; at++) rows = choose(rows, at, true)
    const kept = await act(http, 'keepNotes', { target: 'shared', texts: rows.filter(row => row.chosen).map(row => row.text) })
    assert.equal(kept.saved.length, 150)
    assert.deepEqual(http.calls.at(-1).body.texts, texts.slice(0, 150))
    assert.equal(afterSaving(rows, kept).length, 350)
})

test('The browser sends the text as text, and a full list keeps the server’s sentence', async () => {
    const seen = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'token',
        fetch: async (url, init) => {
            const { pathname, search } = new URL(url)
            if (!pathname.startsWith('/api/spaces/' + space + '/me/')) {
                return Response.json({
                    userId: 'owner', email: 'owner@example.com', displayName: 'Owner',
                    spaces: [space, other].map(item => ({ id: item, name: 'Sample', slug: 'sample', kind: 'team', role: 'member' })),
                })
            }
            seen.push({ path: pathname + search, type: new Headers(init.headers).get('content-type'), body: init.body })
            if (pathname.endsWith('/propose')) return Response.json({ candidates: [] })
            const status = init.method === 'PUT' ? 409 : 400
            const title = status === 409 ? 'This note has changed since.'
                : 'Your notes for every bot are full. Shorten or remove one first.'
            return Response.json({ title }, { status, headers: { 'content-type': 'application/problem+json' } })
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    const scope = { account: 'owner@example.com', space }
    assert.deepEqual(await request('proposeNotes', { ...scope, target: 'shared', text: 'Call me "Sam".' }), { candidates: [] })
    assert.deepEqual(seen[0], { path: base + '/import/propose?target=shared', type: 'text/plain; charset=utf-8', body: 'Call me "Sam".' })
    await assert.rejects(request('addAboutYou', { ...scope, text: 'More' }), error =>
        error instanceof ApiError && error.message === 'Your notes for every bot are full. Shorten or remove one first.')
    await assert.rejects(request('changeAboutYou', { ...scope, note: id, text: 'More', changedAt }), error =>
        error.status === 409 && error.message === 'This note has changed since.')
    // A sheet left open in one space must not write in another.
    await assert.rejects(request('addAboutYou', { ...scope, space: other, text: 'More' }), /belongs to another space/)
    assert.equal(seen.length, 3)
})

test('About you shows the chat source and controls only this membership’s permission', async () => {
    const origin = { threadId: other, messageId: id }
    const http = client(() => ({ savesChatNotesWithoutAsking: false, used: 10, limit: 8000,
        notes: [saved('I like tea.', { writtenBy: 'bot', origin, tainted: true })] }))
    const about = await act(http, 'aboutYou')
    assert.equal(about.savesChatNotesWithoutAsking, false)
    assert.deepEqual(about.notes[0].origin, origin)
    assert.equal(about.notes[0].tainted, true)
    for (const always of [true, false]) {
        await act(http, 'setChatNotes', { always })
        assert.deepEqual(http.calls.at(-1), { method: 'PUT', path: base + '/chat-notes',
            body: { savesChatNotesWithoutAsking: always } })
    }
    await assert.rejects(act(http, 'setChatNotes', { always: 'true' }))
    await act(http, 'undoChatNote', { call: id })
    assert.deepEqual(http.calls.at(-1), { method: 'POST', path: base + '/chat-notes/' + id + '/undo', body: undefined })
    const stale = client(() => { throw new ApiError(409, 'This note has changed since.') })
    await assert.rejects(act(stale, 'undoChatNote', { call: id }), { message: 'This note has changed since.' })
})
