// Search over every conversation: what shows while a person types, the filters, the recent searches, the
// states, the keys, and what a result opens. Run after npm run browser.
// Set DROVER_SEARCH_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { conversationHost, within } from './findHost.mjs'

const busy = 'Too many conversation searches are running right now. Try again in a moment.'

export const checkSearch = (browser, out) => within(240, 'The search check', () => everySize(browser, out))

async function everySize(browser, out) {
    for (const width of [360, 1280]) for (const colorScheme of ['dark', 'light']) {
        const context = await browser.newContext({
            colorScheme, viewport: { width, height: 800 }, hasTouch: width === 360, reducedMotion: 'reduce',
            serviceWorkers: 'block',
        })
        try {
            await exercise(await context.newPage(), width, colorScheme, out)
        } finally {
            await context.close()
        }
    }
}

const mark = (text, words) => {
    const start = text.toLowerCase().indexOf(words)
    return start < 0 ? [] : [{ start, length: words.length }]
}

/** The sample conversation server with searches, recent searches and projects on top. */
async function searchHost(page, out) {
    const host = conversationHost(page, out)
    const { thread, second, bot, other, user } = host
    second.title = 'Harbor plans'
    const secondSpace = { ...user.spaces[0], id: randomUUID(), name: 'Sample second space', slug: 'second' }
    user.spaces.push(secondSpace)
    for (let turn = 0; turn < 40; turn++) {
        const runId = randomUUID()
        const add = (role, text) => host.rows.push({
            id: randomUUID(), threadId: thread.id, role, runId, position: host.rows.length + 1,
            createdAt: new Date(Date.UTC(2026, 11, 22, 8, host.rows.length)).toISOString(),
            ...role === 'user' ? { authorUserId: user.userId } : { runPrincipalUserId: user.userId }, parts: [{ kind: 'text', text }],
        })
        add('user', 'Is part ' + (turn + 1) + ' of the trail open?')
        add('assistant', turn % 9 === 3 ? 'Ask at the **harbor office** about part ' + (turn + 1) + '. The guide is [here](https://guide.example.test).'
            : 'Part ' + (turn + 1) + ' is open.')
    }
    const projects = Array.from({ length: 12 }, (_, at) => ({
        id: randomUUID(), name: 'Harbor trail ' + (at + 1), description: 'A sample project.', instructions: '', botIds: [],
        createdAt: '2026-12-01T10:00:00Z',
    }))
    const files = Array.from({ length: 30 }, (_, at) => ({
        file: { id: randomUUID(), name: at === 28 ? 'harbor-map.pdf' : 'sample-' + at + '.txt', contentType: 'text/plain', size: 2048,
            kind: 'Document' },
        uploadedAt: '2026-12-20T10:00:00Z',
    }))
    const goneFile = randomUUID()
    const found = Object.assign(host, {
        projects, files, asked: [], recent: ['trail map', 'ferry times', 'willow'].map(query => ({ id: randomUUID(), query })),
        elsewhere: Array.from({ length: 12 }, (_, at) => ({ id: randomUUID(), query: 'lantern ' + (at + 1) })),
        refuse: undefined, refuseRecent: false, unindexed: false, gate: undefined, recentGate: undefined,
    })
    const fileHit = ({ id: fileId, name: fileName }) => ({
        fileId, fileName, projectId: projects[0].id, projectName: projects[0].name, sizeBytes: 2048, uploadedAt: '2026-12-20T10:00:00Z',
    })
    function search({ query, more, skip = 0, before, ...filters }) {
        const words = query.toLowerCase()
        const narrowed = filters.mineOnly || filters.botIds || filters.since || filters.until || filters.from || filters.projectId
        const named = projects.filter(({ name }) => name.toLowerCase().includes(words)).map(({ id: projectId, name }) => ({ projectId, name }))
        const attached = 'harbor-map.pdf'.includes(words)
            ? [fileHit(files[28].file), fileHit({ id: goneFile, name: 'harbor-old.pdf' })] : []
        const none = { hits: [], window: 0, older: null, indexed: true }
        if (more) return { ...none, projects: named.slice(skip, skip + 50), projectTotal: named.length }
        if (found.unindexed) return before ? { ...none, indexed: false, window: 2000 }
            : { ...none, indexed: false, window: 2000, older: { sentAt: '2026-12-01T10:00:00Z', messageId: randomUUID(), rank: null } }
        const hits = filters.mineOnly || filters.projectId ? [] : host.rows.filter(row => row.parts[0].text.toLowerCase().includes(words)).map(row => ({
            messageId: row.id, threadId: thread.id, botId: bot.id, botName: bot.name, threadTitle: thread.title, inMainConversation: true,
            fromBot: row.role === 'assistant', sentAt: row.createdAt, snippet: row.parts[0].text, matches: mark(row.parts[0].text, words),
            projectId: null, origin: 'interactive', rootBotId: null,
        }))
        return { ...none, hits, ...narrowed ? {} : { projects: named.slice(0, 10), projectTotal: named.length,
            projectFiles: attached, projectFileTotal: attached.length } }
    }
    found.layer = () => page.route(host.origin + '/api/**', async route => {
        const request = route.request()
        const { pathname, searchParams } = new URL(request.url())
        const name = pathname.replace(/^\/api\/spaces\/[^/]+/, '')
        const problem = (status, title) => route.fulfill({ status, contentType: 'application/problem+json', json: { status, title } })
        if (name === '/api/sign-out') return route.fulfill({ status: 204 })
        if (name === '/api/sign-in') return route.fulfill({ json: user })
        if (name === '/threads/search') {
            const body = request.postDataJSON()
            found.asked.push(body)
            await found.gate
            return found.refuse ? problem(429, found.refuse) : route.fulfill({ json: search(body) })
        }
        if (name.startsWith('/searches/recent')) {
            const id = name.split('/')[3]
            const list = pathname.includes(secondSpace.id) ? 'elsewhere' : 'recent'
            const limit = Math.min(20, Number(searchParams.get('limit') ?? 8))
            if (request.method() === 'GET' && !(limit > 9 && found.refuseRecent)) {
                await found.recentGate
                return route.fulfill({ json: found[list].slice(0, limit) })
            }
            if (found.refuseRecent) return problem(503, 'The server is starting again.')
            if (request.method() === 'POST') {
                const row = { id: randomUUID(), query: request.postDataJSON().query, searchedAt: '2026-12-22T12:00:00Z' }
                found[list] = [row, ...found[list].filter(({ query }) => query.toLowerCase() !== row.query.toLowerCase())]
                return route.fulfill({ json: row })
            }
            found[list] = id ? found[list].filter(row => row.id !== id) : []
            return route.fulfill({ status: 204 })
        }
        if (name === '/projects') return route.fulfill({ json: projects })
        const project = projects.find(({ id }) => name.startsWith('/projects/' + id))
        if (project && name.endsWith('/files')) return route.fulfill({ json: files })
        if (project && name.endsWith(project.id)) return route.fulfill({ json: project })
        return route.fallback()
    })
    return found
}

async function exercise(page, width, theme, out) {
    page.setDefaultTimeout(8000)
    const narrow = width === 360
    const host = await searchHost(page, out)
    await host.start()
    await host.layer()
    const button = (name, exact = true) => page.getByRole('button', { name, exact })
    const field = page.getByRole('textbox', { name: 'Search messages', exact: true })
    const focused = target => target.evaluate(node => node === document.activeElement)
    const says = words => page.getByText(words, { exact: true }).waitFor()
    const act = target => narrow ? target.tap() : target.click()
    async function until(test, what) {
        for (let time = 0; time < 200; time++) {
            if (await test()) return
            await page.waitForTimeout(25)
        }
        assert.fail(what)
    }
    async function capture(state) {
        const problems = await page.evaluate(() => {
            const wide = document.documentElement.scrollWidth > innerWidth ? ['the page scrolls sideways'] : []
            const field = document.querySelector('[aria-label="Search messages"]')
            const area = field?.closest('div[tabindex], main') ?? document.body
            for (const node of area.querySelectorAll('button, [role=button], [role=switch]')) {
                const box = node.getBoundingClientRect()
                if (box.width && (box.width < 43.5 || box.height < 43.5)) wide.push(node.ariaLabel + ' is ' + box.width + ' by ' + box.height)
                if (box.width && box.right > innerWidth + 1) wide.push(node.ariaLabel + ' leaves the screen')
                if (box.width && !node.ariaLabel && !node.textContent.trim()) wide.push('a button has no name')
            }
            return wide
        })
        assert.deepEqual(problems, [], state + ' at ' + width)
        if (process.env.DROVER_SEARCH_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_SEARCH_SHOTS, `${state}-${width}-${theme}.png`),
        })
    }
    try {
        // The key opens the search with the focus in its field, and the recent searches come from the server.
        await page.keyboard.press('Control+Shift+F')
        await until(async () => await field.count() && await focused(field), 'the key puts the focus in the field')
        await says('Recent searches')
        await capture('recent')
        await page.keyboard.press('ArrowDown')
        assert.ok(await focused(button('Search for trail map')))
        await page.keyboard.press('ArrowDown')
        await page.keyboard.press('Tab')
        assert.ok(await focused(button('Remove ferry times')))
        host.refuseRecent = true
        await page.keyboard.press('Enter')
        await says('DroverHand could not remove that search. The server is starting again.')
        await button('Remove ferry times').waitFor()
        await capture('recent-failed')
        host.refuseRecent = false
        await act(button('Try again'))
        await button('Remove ferry times').waitFor({ state: 'detached' })
        await until(() => host.recent.length === 2, 'the server removed it')
        await button('Search for willow').focus()
        await page.keyboard.press('Delete')
        await until(() => host.recent.length === 1, 'Delete removes a row')
        assert.ok(await focused(button('Search for trail map')))

        // Letters typed on a row go on in the field. Only the last words are answered, and one search runs at a time.
        let open
        host.gate = new Promise(resolve => { open = resolve })
        await page.keyboard.press('h')
        assert.ok(await focused(field))
        await field.pressSequentially('arb')
        await until(() => host.asked.length === 1, 'the first search is on its way')
        await field.pressSequentially('or')
        await says('Searching.')
        await capture('searching')
        await page.waitForTimeout(500)
        assert.equal(host.asked.length, 1)
        open()
        await says('21 results.')
        assert.deepEqual(host.asked.map(({ query }) => query), ['harb', 'harbor'])
        for (const title of ['Bots', 'Conversations', 'Projects'])
            await page.getByRole('heading', { name: title, exact: true }).waitFor({ state: 'attached' })
        await field.press('Enter')
        await until(() => host.recent[0].query === 'harbor', 'Enter keeps the words on the server')
        assert.ok(await focused(field), 'Enter leaves the focus in the field')
        await capture('results')

        // The next projects, with the focus on the first new one.
        const more = button('Show 2 more projects')
        await more.scrollIntoViewIfNeeded()
        await act(more)
        await until(() => focused(button('Project Harbor trail 11')), 'the first new project takes the focus')
        await page.getByRole('heading', { name: 'Project files', exact: true }).scrollIntoViewIfNeeded()
        await button('harbor-map.pdf in project Harbor trail 1, 2.0 KB').waitFor()

        // Every row is one step of the arrows, and Home and End go to the ends.
        await page.keyboard.press('Home')
        await until(() => focused(button('Sample harbor desk, sample-harbor')), 'Home goes to the first row')
        await page.keyboard.press('ArrowUp')
        assert.ok(await focused(field))
        await page.keyboard.press('ArrowDown')
        await page.keyboard.press('End')
        const message = part => button(new RegExp('^Reply from Sample scout in Main conversation, .*: Ask at the harbor office about part ' + part + '\\. The guide is here\\.$'), false)
        await until(async () => await message(40).count() && await focused(message(40)), 'End goes to the last row')
        await capture('messages')

        // Filters: what they ask, the chips that stay, and nothing found because of them.
        await field.focus()
        await page.keyboard.press('Tab')
        assert.ok(await focused(button('Filters')))
        await page.keyboard.press('Enter')
        await act(button('Bot, Any bot'))
        await act(button('Sample scout'))
        await act(button('Sample harbor desk'))
        await page.keyboard.press('Escape')
        await button('Bot, Sample scout, Sample harbor desk').waitFor()
        assert.equal(await field.inputValue(), 'harbor', 'Escape closed only the list')
        await act(button('Date, Any time'))
        await act(button('Custom range'))
        await page.getByLabel('Since', { exact: true }).fill('2026-13-01')
        await says('Write the date as YYYY-MM-DD.')
        await page.getByLabel('Since', { exact: true }).fill('2026-12-01')
        await act(button('The bot'))
        await until(() => host.asked.at(-1).from === 'Bot', 'the filters are asked for')
        const { botIds, since, until: last } = host.asked.at(-1)
        assert.deepEqual([botIds, !!since, last], [[host.bot.id, host.other.id], true, undefined])
        await field.scrollIntoViewIfNeeded()
        await says('5 results.')
        await capture('filters')

        // Tab goes through all of it in one order: the field, Filters, the filters, the chips, the results.
        await field.focus()
        const stops = []
        for (let step = 0; step < 15; step++) {
            await page.keyboard.press('Tab')
            stops.push(await page.evaluate(() => document.activeElement.ariaLabel ?? document.activeElement.outerHTML.slice(0, 200)))
        }
        const first = stops.pop()
        assert.deepEqual(stops, ['Filters', 'Bot, Sample scout, Sample harbor desk', 'Project, Any project', 'Date, Custom range',
            'Since', 'Until', 'Anyone', 'Me', 'The bot', 'Mine only', 'Remove Sample scout filter', 'Remove Sample harbor desk filter',
            'Remove Since 2026-12-01 filter', 'Remove From the bot filter'])
        assert.match(first, /^Reply from Sample scout in Main conversation/)
        for (let step = 0; step < 15; step++) await page.keyboard.press('Shift+Tab')
        assert.ok(await focused(field), 'Shift+Tab goes back the same way')
        await page.getByRole('switch', { name: 'Mine only' }).click()
        await act(button('Filters'))
        await says('No results for "harbor" with these filters.')
        await capture('filtered')
        await act(button('Remove Mine only filter'))
        await says('5 results.')
        assert.ok(await focused(button('Filters')))
        await page.getByRole('switch', { name: 'Mine only' }).waitFor({ state: 'detached' })
        await act(button('Remove From the bot filter'))
        await act(button('Remove Since 2026-12-01 filter'))
        await act(button('Remove Sample scout filter'))
        await act(button('Remove Sample harbor desk filter'))
        await says('21 results.')

        // One project, and the way out when nothing in it was found.
        await act(button('Filters'))
        await act(button('Project, Any project'))
        await act(button('Harbor trail 3'))
        await says('No results for "harbor" with these filters.')
        assert.equal(host.asked.at(-1).projectId, host.projects[2].id)
        await button('Project, Harbor trail 3').waitFor()
        await act(button('Filters'))
        await button('Remove Harbor trail 3 filter').waitFor()
        await capture('project')
        await act(button('Clear filters'))
        await says('21 results.')
        assert.equal(host.asked.at(-1).projectId, undefined)
        await button('Remove Harbor trail 3 filter').waitFor({ state: 'detached' })
        assert.ok(await focused(field), 'the button is gone, so the field takes the focus')

        // Nothing found, a refusal, and a space whose old messages are not in the index yet.
        await field.fill('zebra')
        await says('No results for "zebra".')
        await capture('nothing')
        await act(button('Clear the search'))
        assert.equal(await field.inputValue(), '')
        assert.ok(await focused(field))
        host.refuse = busy
        await field.fill('harbor')
        await says('DroverHand could not search. ' + busy)
        await capture('limited')
        host.refuse = undefined
        await act(button('Try again'))
        await says('21 results.')
        host.unindexed = true
        await field.fill('zebra crossing')
        await says('No results for "zebra crossing". Searched your newest 2,000 messages.')
        await act(button('Search older messages'))
        await says('No results for "zebra crossing". Searched your newest 4,000 messages.')
        await until(() => focused(field), 'the button is gone, so the field takes the focus')
        host.unindexed = false

        // A project file opens its project with that file in view. One that is gone says so.
        const shortcut = async () => {
            await page.keyboard.press('Control+Shift+F')
            await until(async () => await field.count() && await focused(field), 'the key works from every screen')
        }
        await field.fill('harbor')
        await says('21 results.')
        const map = button('harbor-map.pdf in project Harbor trail 1, 2.0 KB')
        const seek = async target => {
            await field.focus()
            await page.keyboard.press('ArrowDown')
            for (let step = 0; step < 40 && !(await target.count() && await focused(target)); step++) {
                await page.keyboard.press('ArrowDown')
                await page.waitForTimeout(30)
            }
            assert.ok(await focused(target))
        }
        await seek(map)
        await page.keyboard.press('Enter')
        const row = button('harbor-map.pdf')
        await until(async () => await row.count() && await focused(row), 'the file takes the focus')
        assert.equal(new URL(page.url()).pathname, `/projects/${host.projects[0].id}/files/${host.files[28].file.id}`)
        await capture('project-file')
        await shortcut()
        await seek(button('harbor-old.pdf in project Harbor trail 1, 2.0 KB'))
        await page.keyboard.press('Enter')
        await says('That file is no longer in this project.')
        await capture('file-gone')

        // A message opens at its place with find open on the words. A phone comes back to the same row.
        await shortcut()
        assert.equal(await field.inputValue(), 'harbor')
        await seek(message(22))
        await page.keyboard.press('Enter')
        const find = page.getByRole('textbox', { name: 'Find in conversation with ' + host.bot.name, exact: true })
        await find.waitFor()
        assert.equal(await find.inputValue(), 'harbor')
        await page.locator('[data-find=current]').waitFor()
        await until(() => page.locator('[data-find=current]').evaluate(node => /part 22/.test(node.closest('[data-row]').textContent)),
            'the match is in the message of the result')
        await capture('landed')
        assert.equal(host.recent[0].query, 'harbor')
        if (narrow) {
            await act(button('Back to chats'))
            await until(async () => await message(22).count() && await focused(message(22)), 'the row it came from has the focus')
        }

        // Escape leaves the search for the chats, with nothing of it left but the recent searches.
        await field.focus()
        await page.keyboard.press('Escape')
        const back = narrow ? field : button('Search messages')
        await until(() => focused(back), 'the focus stays where the search opens')
        await button('Runs').waitFor()
        if (narrow) assert.equal(await field.inputValue(), '')
        assert.equal(await page.getByText('21 results.', { exact: true }).count(), 0)
        const heading = page.getByRole('heading', { name: 'Recent searches', exact: true })
        const nothingKept = async () => {
            const kept = await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, location.href, history.state]))
            assert.ok(!/harbor|zebra|willow|lantern/i.test(kept), 'the words stay out of the device and the address')
        }

        // Another space starts without the searches of this one, also while its own are still on the way.
        await shortcut()
        await button('Search for harbor').waitFor()
        await act(button('Close search'))
        await button('Runs').waitFor()
        let arrive
        host.recentGate = new Promise(resolve => { arrive = resolve })
        await act(button('Settings'))
        await act(button('Sample second space'))
        await shortcut()
        await page.waitForTimeout(300)
        assert.deepEqual([await heading.count(), await button('Search for harbor').count()], [0, 0], 'the other space shows none of them')
        arrive()
        await button('Search for lantern 8').waitFor()

        // Eight show. Show all brings the rest, with the focus on the first new one.
        const all = button('Show all recent searches')
        assert.equal(await button('Search for lantern 9').count(), 0)
        await capture('recent-more')
        await page.keyboard.press('ArrowDown')
        await page.keyboard.press('End')
        await until(() => focused(all), 'Show all is the last row')
        host.refuseRecent = true
        await page.keyboard.press('Enter')
        await says('DroverHand could not load more recent searches. The server is starting again.')
        await until(() => focused(all), 'the button is back with the focus')
        await capture('recent-more-failed')
        host.refuseRecent = false
        await act(all)
        await until(async () => await button('Search for lantern 9').count() && await focused(button('Search for lantern 9')),
            'the first new row takes the focus')
        assert.equal(await all.count(), 0)
        await button('Search for lantern 12').waitFor()
        await capture('recent-all')
        await page.keyboard.press('Delete')
        await until(() => host.elsewhere.length === 11, 'Delete removes a row that Show all brought')
        await until(() => focused(button('Search for lantern 10')), 'the next row takes the focus')

        // Signing out leaves none of it on the page or the device. Signing in asks the server again.
        await page.keyboard.press('Escape')
        await act(button('Settings'))
        await act(button('Sign out'))
        await page.getByLabel('Password', { exact: true }).waitFor()
        assert.ok(!/harbor|zebra|willow|lantern/i.test(await page.locator('body').innerText()))
        await nothingKept()
        host.recentGate = new Promise(resolve => { arrive = resolve })
        await page.getByLabel('Email address', { exact: true }).fill(host.user.email)
        await page.getByLabel('Password', { exact: true }).fill(randomUUID())
        await act(button('Sign in'))
        await button('Settings').waitFor()
        await shortcut()
        await page.waitForTimeout(300)
        assert.equal(await heading.count(), 0, 'nothing is left from before signing out')
        arrive()
        await button('Search for harbor').waitFor()
        await act(button('Clear recent searches'))
        await until(() => !host.recent.length, 'the server cleared them')
        assert.equal(await heading.count(), 0)
        assert.equal(host.elsewhere.length, 11, 'the other space keeps its own')
        await nothingKept()
        assert.deepEqual(host.errors.filter(text => !/status of (429|503)/.test(text)), [])
    } catch (error) {
        console.error(width, theme, host.errors, host.asked.slice(-3), (await page.locator('body').innerText()).slice(0, 900))
        if (process.env.DROVER_SEARCH_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_SEARCH_SHOTS, `failed-${width}-${theme}.png`) })
        throw error
    }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkSearch(browser)
        console.log('Search passed at 360 and 1280 px, dark and light.')
    } finally {
        await browser.close()
    }
}
