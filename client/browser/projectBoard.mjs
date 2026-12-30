// A project member works through the shared browser entry with a sample board.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { openMore } from './playwright.mjs'

export async function checkProjectBoard(browser, origin, storageState, shots) {
    for (const width of [360, 1440]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({ storageState, colorScheme, viewport: { width, height: 860 } })
            try {
                await exercise(await context.newPage(), origin, width, colorScheme, shots)
            } finally {
                await context.close()
            }
        }
    }
}

async function exercise(page, origin, width, scheme, shots) {
    page.setDefaultTimeout(8000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    const keyboard = scheme === 'light'
    const act = name => keyboard ? button(name).press('Enter') : button(name).click()
    const project = { id: randomUUID(), name: 'Sample release plan', instructions: '', boardsAllowed: true, showProjectBoards: false, boardEnabled: true }
    const base = '/projects/' + project.id
    const pending = Promise.withResolvers()
    const cards = []
    let reads = 0
    const title = 'Sample review of release notes for a change that affects every supported device'
    await page.route('**/api/spaces/*/bots', route => route.fulfill({ json: [
        { id: 'bot-sample-1844', name: 'Sample bot 1844', handle: 'sample-bot-1844', status: 'active', model: 'sample' },
    ] }))
    await page.route('**/api/spaces/*/projects**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname.split('/').slice(4).join('/')
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === 'projects') return reply([project])
        if (path === 'projects/board-preference' && request.method() === 'PUT') {
            project.showProjectBoards = request.postDataJSON().enabled
            return reply({ enabled: project.showProjectBoards })
        }
        return route.continue()
    })
    await page.route('**/api/spaces/*' + base + '**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname.split(base)[1]
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '') return reply(project)
        if (path === '/threads' || path === '/files') return reply([])
        if (path === '/board' && request.method() === 'PUT') {
            project.boardEnabled = request.postDataJSON().enabled
            return reply({ enabled: project.boardEnabled })
        }
        if (path === '/board') {
            if (++reads === 1) {
                await pending.promise
                return reply({ title: 'Sample board unavailable.' }, 503)
            }
            return reply({ cards, members: [] })
        }
        if (path === '/board/cards') {
            const { title, body } = request.postDataJSON()
            cards.push({ title, body, number: 1, revision: 1, stage: 'backlog', blocked: '', summary: '',
                memberId: null, botId: null, parents: [], comments: [], more: false })
            return reply(cards[0])
        }
        if (path === '/board/cards/1') {
            if (request.method() === 'PUT') {
                const { startBot, ...fields } = request.postDataJSON()
                Object.assign(cards[0], fields, { revision: cards[0].revision + 1 })
                if (startBot) cards[0].stage = 'working'
            }
            return reply(cards[0])
        }
        return route.continue()
    })
    async function check(state) {
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button]')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || box.right <= innerWidth + 1
            })), state)
        if (shots) await page.screenshot({ path: shots + '/board-' + width + '-' + scheme + '-' + state + '.png' })
    }
    await page.goto(origin)
    await openMore(page, keyboard)
    await act('Projects')
    await act(project.name)
    await act('Details')
    await button('Show optional tools').waitFor()
    assert.equal(await button('Board').count(), 0)
    assert.equal(await button('Disable board').count(), 0)
    assert.equal(await button('Show project boards').count(), 0)
    await check('hidden')
    await act('Show optional tools')
    await check('options')
    await act('Show project boards')
    await button('Board').waitFor()
    await act('Hide project boards')
    await button('Board').waitFor({ state: 'hidden' })
    assert.equal(reads, 0)
    await act('Show project boards')
    await act('Disable board')
    await act('Enable board')
    await page.getByText('Loading board…').waitFor()
    await check('loading')
    pending.resolve()
    await page.getByText('Sample board unavailable.').waitFor()
    await check('failed')
    await act('Try again')
    await page.getByText('Add the first card to plan work with your space.').waitFor()
    await check('empty')
    await act('Add card')
    await page.getByLabel('Card title', { exact: true }).fill(title)
    await act('Create card')
    await button('P-1 ' + title).waitFor()
    await check('card')
    await act('P-1 ' + title)
    await act('Move to, Backlog')
    await act('Ready')
    await check('edit')
    // The old card can still be visible while the editor closes. Wait for the board
    // reload before checking that hiding the board makes no further requests.
    async function refreshesBoard(action) {
        await Promise.all([
            page.waitForResponse(response => response.request().method() === 'GET' &&
                new URL(response.url()).pathname.endsWith(base + '/board')),
            act(action),
        ])
    }
    await refreshesBoard('Save card')
    await button('Save card').waitFor({ state: 'detached' })
    await button('P-1 ' + title).waitFor()
    assert.equal(cards[0].stage, 'ready')
    cards[0].botId = 'bot-sample-1844'
    await act('P-1 ' + title)
    await button('Start bot').waitFor()
    await check('dispatch')
    await refreshesBoard('Start bot')
    await button('Start bot').waitFor({ state: 'detached' })
    assert.equal(cards[0].stage, 'working')
    const previous = reads
    project.showProjectBoards = false
    await act('Refresh project')
    await button('Board').waitFor({ state: 'hidden' })
    await page.getByText('Shared instructions', { exact: true }).waitFor()
    assert.equal(reads, previous)
    assert.deepEqual(errors, [])
}
