import test from 'node:test'
import assert from 'node:assert/strict'
import { implementedActions } from '../src/actions.ts'
import { handlePages, pageActions } from '../src/pagesHandlers.ts'
import { readAsk, readPage, readPageLink, readPages } from '../src/pages.ts'
import { pagesPath, readScreen } from '../src/screenRoutes.ts'
import { projectMessage } from '../src/view.ts'

const ids = {
    page: '18181818-1818-4181-8181-181818181818',
    bot: '11111111-1111-4111-8111-111111111111',
    thread: '16161616-1616-4161-8161-161616161616',
    run: '17171717-1717-4171-8171-171717171717',
    space: '99999999-9999-4999-8999-999999999999',
}

function listed(overrides = {}) {
    return {
        id: ids.page,
        title: 'Weekly figures',
        kind: 'board',
        botId: ids.bot,
        botName: 'Atlas',
        threadId: ids.thread,
        version: 2,
        changedAt: '2026-12-18T12:00:00Z',
        ...overrides,
    }
}

test('the Pages screen has its own address', () => {
    assert.deepEqual(readScreen('/pages'), { tab: 'Pages' })
    assert.deepEqual(readScreen('/pages/' + ids.page), { tab: 'Pages', page: ids.page })
    assert.equal(pagesPath(ids.page), '/pages/' + ids.page)
    assert.equal(readScreen('/pages/more'), undefined)
})

test('page projections keep the board figures and drop unread fields', () => {
    const page = readPage({
        ...listed(),
        kept: true,
        body: { kind: 'board', title: 'Weekly figures', figures: [{ label: 'Open', value: '4', state: 'ok', extra: true }] },
        refreshNote: 'Open could not be refreshed.',
        versions: [{ version: 2, changedAt: '2026-12-18T12:00:00Z' }],
        reads: [{ tool: 'time.now' }],
    })
    assert.equal(page.body.figures[0].value, '4')
    assert.equal(page.refreshNote, 'Open could not be refreshed.')
    assert.equal(readPages([listed()]).length, 1)
    assert.deepEqual(readAsk({ threadId: ids.thread, runId: ids.run }), { threadId: ids.thread, runId: ids.run })
    assert.deepEqual(readPageLink({ pageId: ids.page, title: 'Weekly figures' }), { id: ids.page, title: 'Weekly figures' })
})

test('a page reference stays quoted reference material in the conversation', () => {
    const message = projectMessage({
        id: ids.thread,
        role: 'user',
        createdAt: '2026-12-18T12:00:00Z',
        authorUserId: ids.bot,
        parts: [
            {
                kind: 'page_reference',
                text: 'Ship the notes.',
                pageReference: { pageId: ids.page, title: 'Weekly report', version: 1 },
            },
            { kind: 'text', text: 'What changed?' },
        ],
    }, ids.bot)
    assert.equal(message.text, 'What changed?')
    assert.deepEqual(message.pageQuote, { id: ids.page, title: 'Weekly report', excerpt: 'Ship the notes.' })
})

test('page actions are registered and call the space routes', async () => {
    for (const action of pageActions) assert.equal(implementedActions.includes(action), true)
    const calls = []
    const http = {
        spaceId: ids.space,
        request: async (method, path, body) => {
            calls.push({ method, path, body })
            if (path.endsWith('/ask')) return { status: 200, value: { threadId: ids.thread, runId: ids.run } }
            if (path.includes('/pages?') || path.endsWith('/pages')) return { status: 200, value: [listed()] }
            return {
                status: 200,
                value: {
                    ...listed(),
                    kept: true,
                    body: { kind: 'board', title: 'Weekly figures', figures: [{ label: 'Open', value: '4' }] },
                    refreshNote: null,
                    versions: [{ version: 2, changedAt: '2026-12-18T12:00:00Z' }],
                },
            }
        },
    }
    await handlePages(http, 'pages', { q: 'week' })
    await handlePages(http, 'page', { page: ids.page, version: 1 })
    await handlePages(http, 'refreshPage', { page: ids.page })
    await handlePages(http, 'askPage', { page: ids.page, text: 'Why?' })
    assert.deepEqual(calls.map(item => item.method + ' ' + item.path), [
        `GET /api/spaces/${ids.space}/pages?q=week`,
        `GET /api/spaces/${ids.space}/pages/${ids.page}?version=1`,
        `POST /api/spaces/${ids.space}/pages/${ids.page}/refresh`,
        `POST /api/spaces/${ids.space}/pages/${ids.page}/ask`,
    ])
})
