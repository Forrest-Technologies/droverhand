import test from 'node:test'
import assert from 'node:assert/strict'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { dreamActions } from '../src/dreamHandlers.ts'
import { dreamOutcome, editedSince, placeOf, untouched } from '../src/dreams.ts'
import { placeFixes } from '../src/skillProposals.ts'

const space = '99999999-9999-4999-8999-999999999999'
const bot = '77777777-7777-4777-8777-777777777777'
const id = '55555555-5555-4555-8555-555555555555'
const scope = { account: 'owner@example.com', space }
const root = `/api/spaces/${space}`
const dream = {
    id, status: 'waiting', line: 'Scout tidied its notes overnight: 2 merged, 1 new loop.',
    changes: [
        { kind: 'merged', list: null, before: [{ text: 'Likes tea', due: null }, { text: 'Drinks tea', due: null }],
            after: { text: 'Drinks tea', due: null }, source: null },
        { kind: 'added', list: 'loops', before: [], after: { text: 'Send the map', due: '2026-12-24T09:00:00Z' },
            source: { threadId: bot, messageId: id } },
    ],
    leftOut: 0, kept: 0, unchanged: 3, tainted: false, canUndo: false, undoUntil: null, createdAt: '2026-12-22T02:00:00Z',
}

async function signedIn(answer) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'csrf-token',
        async fetch(url, init) {
            const requested = new URL(url).pathname
            if (requested === '/api/antiforgery') return Response.json({})
            if (requested === '/api/sign-in') return Response.json({
                userId: 'owner', email: 'owner@example.com', displayName: 'Owner',
                spaces: [{ id: space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' }],
            })
            calls.push([init.method, requested, ...init.body === undefined ? [] : [JSON.parse(init.body)]])
            return answer(requested)
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request, calls }
}

test('overnight changes are read, answered and undone', async () => {
    const { request, calls } = await signedIn(path => Response.json(
        path.endsWith('/dreams') ? { dreams: [{ ...dream, decidedAt: null }] }
            : { ...dream, status: path.endsWith('/undo') ? 'undone' : 'applied' }))
    assert.deepEqual(await request('dreams', { ...scope, bot }), [dream])
    assert.equal((await request('answerDream', { ...scope, dream: id, approved: true })).status, 'applied')
    await request('answerDream', { ...scope, dream: id, approved: false })
    assert.equal((await request('undoDream', { ...scope, dream: id })).status, 'undone')
    assert.deepEqual(calls, [
        ['GET', `${root}/bots/${bot}/dreams`],
        ['POST', `${root}/dreams/${id}/decision`, { approved: true }],
        ['POST', `${root}/dreams/${id}/decision`, { approved: false }],
        ['POST', `${root}/dreams/${id}/undo`],
    ])
    for (const action of dreamActions) assert.ok(implementedActions.includes(action), action)
})

test('a link keeps both entries available for review and undo', async () => {
    const linked = { ...dream.changes[0], kind: 'linked', list: 'loops', after: null }
    const { request } = await signedIn(() => Response.json({
        dreams: [{ ...dream, status: 'applied', canUndo: true, changes: [linked] }],
    }))
    const [row] = await request('dreams', { ...scope, bot })
    assert.equal(row.canUndo, true)
    assert.deepEqual(row.changes, [linked])
})

test('a refusal keeps the server’s sentence, and a failure says how to go on', async () => {
    let answer
    const { request, calls } = await signedIn(() => answer())
    const title = 'Everything here was changed since. Undoing would lose those edits.'
    answer = () => Response.json({ status: 409, title }, { status: 409, headers: { 'content-type': 'application/problem+json' } })
    await assert.rejects(request('undoDream', { ...scope, dream: id }), { status: 409, message: title })
    answer = () => Response.json({}, { status: 404 })
    await assert.rejects(request('answerDream', { ...scope, dream: id, approved: true }),
        { status: 404, message: 'These changes are no longer available.' })
    answer = () => Response.json({}, { status: 503 })
    await assert.rejects(request('dreams', { ...scope, bot }), { message: 'Couldn’t check for overnight changes. Try again.' })
    answer = () => Response.json({ dreams: [{ ...dream, status: 'other' }] })
    await assert.rejects(request('dreams', { ...scope, bot }), { message: 'The server’s overnight changes could not be read.' })
    const sent = calls.length
    await assert.rejects(request('answerDream', { ...scope, dream: '../x', approved: true }))
    await assert.rejects(request('answerDream', { ...scope, dream: id }))
    assert.equal(calls.length, sent)
})

test('each state and every edit since is said in words', () => {
    assert.equal(dreamOutcome(dream), undefined)
    assert.equal(dreamOutcome({ ...dream, status: 'undone' }), 'Changes undone')
    assert.equal(editedSince(dream), '')
    assert.equal(dreamOutcome({ ...dream, status: 'closed' }), 'Closed')
    assert.equal(editedSince({ ...dream, status: 'closed', leftOut: 2 }), 'The notes or the plan changed since.')
    assert.equal(editedSince({ ...dream, leftOut: 1 }), '1 change left out, because the entry was edited since.')
    assert.equal(editedSince({ ...dream, status: 'applied', leftOut: 1 }), '1 change not applied, because the entry was edited since.')
    assert.equal(editedSince({ ...dream, status: 'undone', leftOut: 1, kept: 2 }), '2 changes stayed, because each entry was edited since.')
    assert.equal(untouched(dream), '3 other entries stay as they are.')
    assert.equal(untouched({ ...dream, unchanged: 0 }), '')
    assert.deepEqual(dream.changes.map(placeOf), ['Notes', 'Open loops'])
})

test('the line stands below the last message before that night', () => {
    const rows = [{ id: 'm1', createdAt: '2026-12-21T20:00:00Z' }, { id: 'm2', createdAt: '2026-12-22T09:00:00Z' }]
    assert.deepEqual([...placeFixes([dream], rows, true).after.keys()], ['m1'])
    assert.deepEqual(placeFixes([dream], [rows[1]], true).end, [dream])
})
