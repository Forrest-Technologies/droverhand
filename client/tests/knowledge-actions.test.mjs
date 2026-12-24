import assert from 'node:assert/strict'
import test from 'node:test'
import { createApiTransport } from '../src/actions.ts'
import { bytesHandle } from '../src/attachmentHost.ts'
import { knowledgeActions, readKnowledgeView } from '../src/knowledgeHandlers.ts'

const space = '99999999-9999-4999-8999-999999999999'
const base = '21212121-2121-4121-8121-212121212121'
const page = '31313131-3131-4131-8131-313131313131'
const change = '41414141-4141-4141-8141-414141414141'
const bot = '11111111-1111-4111-8111-111111111111'
const owner = '51515151-5151-4151-8151-515151515151'
const scope = { account: 'owner@example.com', space }
const root = `/api/spaces/${space}`
const at = '2026-12-20T10:00:00.123456+00:00'
const zip = new Uint8Array([80, 75, 3, 4, 9])

const listed = { id: page, path: 'work/plan', title: 'Plan', tainted: true, updatedAt: at }
const read = {
    ...listed, baseId: base, text: 'See [Start](index.md).', source: null,
    links: [{ path: 'index', id: null, title: null }], linkedFrom: [], createdAt: at,
}
const own = { id: base, name: null, botId: bot, bots: [{ botId: bot, canWrite: true }], pages: 1, unchecked: 1, updatedAt: at }
const line = {
    id: change, number: 3, pageId: page, operationId: change, kind: 'changed', path: 'work/plan', title: 'Plan',
    userId: owner, botId: null, threadId: null, at,
}
const review = {
    reviewed: 'digest one', otherFiles: 1, problem: null,
    pages: [{ path: 'work/plan', title: 'Plan', text: 'First.', cut: false, change: 'replaces', problem: null }],
}

const problem = (status, title) =>
    Response.json({ status, ...(title && { title }) }, { status, headers: { 'content-type': 'application/problem+json' } })

async function signedIn(routes, { pick, save, store } = {}) {
    const calls = []
    const request = createApiTransport({
        mode: 'browser',
        readAntiforgery: () => 'csrf-token',
        files: { pick, save },
        ...(store && { store }),
        async fetch(url, init) {
            const { pathname, search } = new URL(url)
            if (pathname === '/api/antiforgery') return Response.json({})
            if (pathname === '/api/sign-in') return Response.json({
                userId: owner, email: 'owner@example.com', displayName: 'Owner',
                spaces: [{ id: space, name: 'Sample', slug: 'sample', kind: 'team', role: 'admin' }],
            })
            if (pathname.endsWith('/files/rules')) return Response.json({ maxFileBytes: 100 })
            const key = `${init.method} ${pathname.replace(root, '')}`
            calls.push([key + search, typeof init.body === 'string' ? JSON.parse(init.body) : init.body && [...init.body]])
            const answer = routes[key]
            if (!answer) throw new Error('unexpected ' + key)
            return answer()
        },
    })
    await request('login', { address: 'https://example.com', email: 'owner@example.com', password: 'secret-password' })
    return { request: (action, args) => request(action, { ...scope, ...args }), calls }
}

const answers = (value, status = 200) => () => Response.json(value, { status })

test('Every knowledge action uses the route and the body the server has for it', async () => {
    const wrote = { page: read, changeId: change }
    const { request, calls } = await signedIn({
        'GET /knowledge': answers({ bases: [own], pages: 1, maxPages: null, maxPageCharacters: 20000 }),
        'POST /knowledge': answers({ ...own, name: 'Office', botId: null }, 201),
        [`PUT /knowledge/${base}`]: answers(own),
        [`DELETE /knowledge/${base}`]: () => new Response(null, { status: 204 }),
        [`POST /bots/${bot}/knowledge`]: answers(own),
        [`GET /knowledge/${base}/pages`]: answers([listed]),
        [`GET /knowledge/${base}/pages/${page}`]: answers(read),
        [`POST /knowledge/${base}/pages`]: answers(wrote, 201),
        [`PUT /knowledge/${base}/pages/${page}`]: answers(wrote),
        [`POST /knowledge/${base}/pages/${page}/approve`]: answers(wrote),
        [`DELETE /knowledge/${base}/pages/${page}`]: answers({ page: null, changeId: change }),
        [`GET /knowledge/${base}/changes`]: answers({ changes: [line], older: 2 }),
        [`GET /knowledge/${base}/changes/${change}`]: answers({ change: line, before: null, after: { path: 'a', title: 'A', text: '', tainted: false } }),
        [`POST /knowledge/${base}/changes/${change}/undo`]: answers(wrote),
        [`POST /knowledge/${base}/search`]: answers([{ id: page, path: 'a', title: 'A', tainted: false, snippet: 'a plan', matches: [{ start: 2, length: 4 }] }]),
        [`GET /knowledge/${base}/graph`]: answers({ pages: [listed], links: [{ from: page, to: null, path: 'index' }] }),
        'GET /memory-search': answers({ state: 'waiting', sentence: 'Search index: 2 messages waiting.', waiting: 2, connectionId: null, model: null }),
    })
    const fields = { path: 'work/plan', title: 'Plan', text: 'Text' }
    const bots = [{ botId: bot, canWrite: false }]
    assert.deepEqual((await request('knowledge')).bases, [own])
    await request('createKnowledgeBase', { name: 'Office', bots })
    await request('changeKnowledgeBase', { base, name: 'Office', bots })
    assert.equal(await request('removeKnowledgeBase', { base }), null)
    await request('openBotKnowledge', { bot })
    assert.deepEqual(await request('knowledgePages', { base }), [listed])
    assert.deepEqual(await request('knowledgePage', { base, page }), read)
    await request('createKnowledgePage', { base, ...fields })
    await request('changeKnowledgePage', { base, page, ...fields, updatedAt: at })
    await request('approveKnowledgePage', { base, page, updatedAt: at })
    assert.deepEqual(await request('removeKnowledgePage', { base, page }), { page: null, changeId: change })
    const history = await request('knowledgeHistory', { base, page, before: 4 })
    // The person who is signed in is told that a change is their own. Nobody else can be named.
    assert.deepEqual([history.older, history.changes[0].mine], [2, true])
    await request('knowledgeHistory', { base })
    await request('knowledgeChange', { base, change })
    await request('undoKnowledgeChange', { base, change })
    await request('searchKnowledge', { base, query: ' a & plan ' })
    await request('knowledgeGraph', { base })
    assert.equal((await request('memorySearch')).sentence, 'Search index: 2 messages waiting.')
    const pages = `/knowledge/${base}/pages`
    assert.deepEqual(calls, [
        ['GET /knowledge', undefined],
        ['POST /knowledge', { name: 'Office', bots }],
        [`PUT /knowledge/${base}`, { name: 'Office', bots }],
        [`DELETE /knowledge/${base}`, undefined],
        [`POST /bots/${bot}/knowledge`, undefined],
        [`GET ${pages}`, undefined],
        [`GET ${pages}/${page}`, undefined],
        [`POST ${pages}`, fields],
        // The time goes back as it came, with its microseconds.
        [`PUT ${pages}/${page}`, { ...fields, expectedUpdatedAt: at }],
        [`POST ${pages}/${page}/approve`, { expectedUpdatedAt: at }],
        [`DELETE ${pages}/${page}`, undefined],
        [`GET /knowledge/${base}/changes?page=${page}&before=4`, undefined],
        [`GET /knowledge/${base}/changes`, undefined],
        [`GET /knowledge/${base}/changes/${change}`, undefined],
        [`POST /knowledge/${base}/changes/${change}/undo`, undefined],
        [`POST /knowledge/${base}/search`, { query: 'a & plan' }],
        [`GET /knowledge/${base}/graph`, undefined],
        ['GET /memory-search', undefined],
    ])
    assert.equal(new Set(knowledgeActions).size, 21)
})

test('An empty search and an id that is not one send nothing', async () => {
    const { request, calls } = await signedIn({})
    assert.deepEqual(await request('searchKnowledge', { base, query: '   ' }), [])
    await assert.rejects(request('knowledgePages', { base: '../bots' }), { message: 'Choose a knowledge base first.' })
    await assert.rejects(request('knowledgePage', { base, page: 'x' }), { message: 'Choose a page first.' })
    await assert.rejects(request('undoKnowledgeChange', { base, change: '1/2' }), { message: 'Choose a change first.' })
    assert.deepEqual(calls, [])
})

test('A refusal keeps the server’s sentence, and a silent one gets its own', async () => {
    let answer
    const path = `/knowledge/${base}/pages/${page}`
    const { request } = await signedIn({ [`PUT ${path}`]: () => answer, [`GET ${path}`]: () => answer, [`DELETE /knowledge/${base}`]: () => answer })
    const save = () => request('changeKnowledgePage', { base, page, path: 'a', title: 'A', text: 'my words', updatedAt: at })
    for (const [response, status, message] of [
        [problem(409, 'This page has changed since you opened it.'), 409, 'This page has changed since you opened it.'],
        [problem(400, 'Give the page a title.'), 400, 'Give the page a title.'],
        [problem(404), 404, 'This page or knowledge base is no longer here.'],
        [problem(500, 'my words broke'), 500, 'The server did not confirm the change. Try again.'],
    ]) {
        answer = response
        await assert.rejects(save(), error => {
            assert.deepEqual([error.status, error.message], [status, message])
            assert.ok(!error.message.includes('my words'))
            return true
        })
    }
    answer = problem(403)
    await assert.rejects(request('removeKnowledgeBase', { base }), { message: 'Only an owner or admin can change a shared knowledge base.' })
    answer = problem(502)
    await assert.rejects(request('knowledgePage', { base, page }), { message: 'The server did not answer. Try again.' })
    answer = Response.json({ ...read, text: 5 })
    await assert.rejects(request('knowledgePage', { base, page }), { message: 'The server’s knowledge could not be read.' })
})

test('An archive is reviewed, and the import sends the same bytes with that review', async () => {
    let released = 0
    const { request, calls } = await signedIn({
        [`POST /knowledge/${base}/import-file/review`]: answers(review),
        [`POST /knowledge/${base}/import-file`]: answers({ created: 0, replaced: 1, leftOut: 0, changeId: change }),
    }, { pick: async () => ({ ...bytesHandle({ name: 'notes.zip', bytes: zip }), release: () => { released++ } }) })
    assert.deepEqual(await request('reviewKnowledgeImport', { base }), review)
    assert.equal(released, 1)
    assert.deepEqual(await request('importKnowledge', { base, reviewed: 'digest one', replace: true }),
        { created: 0, replaced: 1, leftOut: 0, changeId: change })
    assert.deepEqual(calls, [
        [`POST /knowledge/${base}/import-file/review`, [...zip]],
        [`POST /knowledge/${base}/import-file?reviewed=digest%20one&replace=true`, [...zip]],
    ])
    // The bytes are let go once they are kept.
    await assert.rejects(request('importKnowledge', { base, reviewed: 'digest one' }), { message: 'Review the import again before you keep it.' })
})

test('A folder goes as its paths and texts, and the files left on the device are counted', async () => {
    const { request, calls } = await signedIn({ [`POST /knowledge/${base}/import-file/review`]: answers(review) })
    const files = [{ path: 'work/plan.md', text: 'First.' }]
    assert.equal((await request('reviewKnowledgeImport', { base, folder: { files, others: 4 } })).otherFiles, 5)
    assert.equal((await request('reviewKnowledgeImport', { base, again: true })).otherFiles, 5)
    assert.deepEqual(calls.map(call => call[1]), [{ files }, { files }])
})

test('An import that changed since the review can be reviewed again without choosing it again', async () => {
    let picks = 0
    const { request } = await signedIn({
        [`POST /knowledge/${base}/import-file/review`]: answers(review),
        [`POST /knowledge/${base}/import-file`]: () => problem(409, 'This import is not what you reviewed. Review it again.'),
    }, { pick: async () => { picks++; return bytesHandle({ name: 'notes.zip', bytes: zip }) } })
    await request('reviewKnowledgeImport', { base })
    await assert.rejects(request('importKnowledge', { base, reviewed: 'digest one' }),
        { status: 409, message: 'This import is not what you reviewed. Review it again.' })
    assert.deepEqual(await request('reviewKnowledgeImport', { base, again: true }), review)
    assert.equal(picks, 1)
    await assert.rejects(request('importKnowledge', { base, reviewed: 'another' }), { message: 'Review the import again before you keep it.' })
})

test('A closed file window, a file that is too large and a refusal without words each have their own end', async () => {
    const file = bytes => bytesHandle({ name: 'notes.zip', bytes })
    const picks = [null, { problem: 'The file could not be opened.' }, file(new Uint8Array(101)), file(zip), file(zip)]
    const refusals = [problem(413), problem(413, 'This archive is larger once unpacked than this server takes.')]
    const { request, calls } = await signedIn({ [`POST /knowledge/${base}/import-file/review`]: () => refusals.shift() },
        { pick: async () => picks.shift() })
    const choose = () => request('reviewKnowledgeImport', { base })
    assert.equal(await choose(), null)
    await assert.rejects(choose(), { message: 'The file could not be opened.' })
    await assert.rejects(choose(), { status: 413, message: 'This import is larger than this server takes at once.' })
    assert.deepEqual(calls, [])
    await assert.rejects(choose(), { status: 413, message: 'This import is larger than this server takes at once.' })
    await assert.rejects(choose(), { status: 413, message: 'This archive is larger once unpacked than this server takes.' })
})

test('The archive is saved under the base’s name, and the screen gets a receipt instead of bytes', async () => {
    const saved = []
    const { request, calls } = await signedIn({
        [`GET /knowledge/${base}/export`]: () => new Response(zip, { headers: { 'content-type': 'application/zip', 'content-disposition': 'attachment; filename="knowledge.zip"' } }),
    }, { save: async file => { saved.push(file) } })
    assert.equal(await request('exportKnowledge', { base, name: 'Team: handbook' }), 'Saved Team handbook.zip.')
    assert.deepEqual([saved[0].name, saved[0].contentType, [...saved[0].bytes]], ['Team handbook.zip', 'application/zip', [...zip]])
    assert.deepEqual(calls, [[`GET /knowledge/${base}/export`, undefined]])
})

test('The device keeps ids and choices, never a path, a title or a search', async () => {
    const { request, calls } = await signedIn({})
    assert.deepEqual(await request('knowledgeView'), {})
    const view = { base, asList: true, open: [[page, 2]] }
    await request('knowledgeView', { keep: view })
    assert.deepEqual(await request('knowledgeView'), view)
    assert.deepEqual(calls, [])
    assert.deepEqual(readKnowledgeView('{"base":"x","asList":"yes","open":[["x",1],["' + page + '",0],["' + page + '",1]],"query":"plan"}'),
        { open: [[page, 1]] })
    assert.deepEqual(readKnowledgeView('not json'), {})
})
