// Find in an open conversation, its keys, and what a refresh reads after an old link.
// Run after npm run browser. Set DROVER_FIND_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { conversationHost, within } from './findHost.mjs'

// About two minutes on a slow laptop.
export const checkFind = (browser, out) => within(300, 'The find check', () => everySize(browser, out))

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

function sample(host) {
    const { thread, user } = host
    const rows = []
    const add = (role, parts, runId) => rows.push({
        id: randomUUID(), threadId: thread.id, role, runId, position: rows.length + 1,
        createdAt: new Date(Date.UTC(2026, 11, 22, 8, rows.length)).toISOString(),
        ...role === 'user' ? { authorUserId: user.userId } : { runPrincipalUserId: user.userId }, parts,
    })
    const text = value => ({ kind: 'text', text: value })
    const call = (toolName, args) => ({ kind: 'tool_call', toolCallId: randomUUID(), toolName, arguments: JSON.stringify(args) })
    const special = {
        70: () => [text('Here is the plan.\n\n```\nconst cedar = plan("north ridge")\nopen("' +
            'one more step, '.repeat(16) + '", cedar)\n```\n\nThe code opens it.')],
        72: () => [text('| Place | Grade | Water | Shelter | Permit |\n| --- | --- | --- | --- | --- |\n' +
            '| North ridge | Easy | Two streams | One hut | Ask for juniper |')],
        74: () => [call('map_lookup', { place: 'ridge' }), call('skill_load', { name: 'lantern-log' })],
        78: () => [text('The harbor keeps two pages.'), { kind: 'source', url: 'https://tides.example.test/heron', text: 'Sample tide table' },
            { kind: 'source', url: 'https://harbor.example.test/log', text: 'Harbor log' }],
        76: () => [call('delegate', { bot_id: host.other.id, task: 'Ask the harbor office about the ferry.' }),
            call('knowledge.search', { query: 'shore' })],
    }
    for (let turn = 0; turn < 90; turn++) {
        const run = randomUUID()
        add('user', [text('Is part ' + (turn + 1) + ' of the trail open' + (turn % 30 === 5 ? ', the willow part?' : '?'))], run)
        add('assistant', special[turn]?.() ?? [text('Part ' + (turn + 1) + ' is open. ' +
            (turn % 11 === 0 ? 'A **Willow** marks the turn, and willows line the stream. ' : '') +
            'Take the sample map and check the weather before you leave. '.repeat(1 + turn % 3))], run)
        const page = { title: 'Egret nests', link: '/knowledge/' + randomUUID() + '/' + randomUUID() }
        if (turn === 76) add('tool', [{ kind: 'tool_result', toolCallId: rows.at(-1).parts[0].toolCallId, isError: false,
            result: JSON.stringify('The harbor office says the ferry runs until six.') }, { kind: 'tool_result', toolCallId: rows.at(-1).parts[1].toolCallId,
            isError: false, result: JSON.stringify({ results: [page] }) }], run)
    }
    return rows
}

async function exercise(page, width, theme, out) {
    page.setDefaultTimeout(8000)
    const narrow = width === 360
    const host = conversationHost(page, out)
    host.rows = sample(host)
    await host.start()
    const bar = page.getByTestId('find-bar')
    const button = name => page.getByRole('button', { name, exact: true })
    const act = name => narrow ? button(name).tap() : button(name).click()
    const field = page.getByLabel('Find in conversation with ' + host.bot.name, { exact: true })
    const composer = page.getByTestId('chat-composer')
    const current = page.getByTestId('chat-history').locator('[data-find=current]')
    const status = words => bar.getByText(words, { exact: true }).first().waitFor()
    const spoken = () => bar.locator('[aria-live=polite]').innerText()
    const focused = locator => locator.evaluate(node => node === document.activeElement)
    async function taken(key, change = {}) {
        return page.evaluate(([key, change]) => {
            const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...change })
            document.activeElement.dispatchEvent(event)
            return event.defaultPrevented
        }, [key, change])
    }
    async function capture(state) {
        const problems = await page.evaluate(() => {
            const wide = document.documentElement.scrollWidth > innerWidth ? ['sideways scroll'] : []
            return [...wide, ...[...document.querySelectorAll('[data-testid=find-bar] [role=button],[data-testid=find-bar] input')]
                .filter(node => {
                    const box = node.getBoundingClientRect()
                    return box.left < 0 || box.right > innerWidth || box.height < 44 || box.width < 44
                }).map(node => node.getAttribute('aria-label')), ...innerWidth === 360 ? thirdRow() : []]
            function thirdRow() {
                const middles = [...document.querySelectorAll('[data-testid=find-bar] [role=button]')].map(node => {
                    const box = node.getBoundingClientRect()
                    return box.top + box.height / 2
                })
                return Math.max(...middles) - Math.min(...middles) > 2 ? ['more than two rows'] : []
            }
        })
        assert.deepEqual(problems, [], state + ' at ' + width)
        if (process.env.DROVER_FIND_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_FIND_SHOTS, `${state}-${width}-${theme}.png`),
        })
    }
    // The match is drawn in the middle third of the list, or as near as the list can scroll.
    async function landed(words) {
        await page.waitForFunction(words => {
            const list = document.querySelector('[data-testid=chat-history]')
            const match = list.querySelector('[data-find=current]')
            if (!match || match.textContent.toLowerCase() !== words) return false
            const box = list.getBoundingClientRect()
            const at = match.getClientRects()[0]
            const middle = at.top + at.height / 2 - box.top
            const end = list.scrollTop < 2 || list.scrollTop + list.clientHeight > list.scrollHeight - 2
            return at.left >= box.left && at.right <= box.right && middle > 0 && middle < box.height &&
                (end || middle > box.height / 3 - 2 && middle < box.height * 2 / 3 + 2)
        }, words)
        assert.equal(await current.count(), 1)
        assert.equal(await page.getByTestId('find-ring').count(), 1)
    }
    try {
        // find shortcut capture: the browser's own find bar never opens over a conversation.
        await composer.focus()
        for (const [key, change] of [['F3'], ['g', { ctrlKey: true }], ['g', { metaKey: true, shiftKey: true }]])
            assert.equal(await taken(key, change), false, key + ' stays with the browser while the bar is closed')
        assert.equal(await taken('f', { ctrlKey: true }), true)
        await bar.waitFor()
        assert.ok(await focused(field))
        await capture('open')
        assert.ok(await button('Next match').isDisabled())
        await page.keyboard.press('Escape')
        await bar.waitFor({ state: 'detached' })
        assert.ok(await focused(composer), 'Escape gives the focus back')
        assert.equal(await taken('f', { metaKey: true }), true)
        await bar.waitFor()

        // Typing, stepping and wrapping.
        await field.pressSequentially('willow')
        await status('1 of 7 in loaded messages')
        assert.equal(await spoken(), '7 matches in loaded messages')
        await landed('willow')
        await capture('match')
        await page.keyboard.press('Enter')
        await status('2 of 7 in loaded messages')
        assert.match(await spoken(), /^Match 2 of 7, in (your message|Sample scout’s reply), /)
        await landed('willow')
        await page.keyboard.press('Shift+Enter')
        await status('1 of 7 in loaded messages')
        await page.keyboard.press('Shift+Enter')
        await status('7 of 7 in loaded messages')
        assert.match(await spoken(), /^At the last match\. Match 7 of 7/)
        await landed('willow')
        assert.equal(await taken('F3'), true)
        await status('1 of 7 in loaded messages')
        assert.match(await spoken(), /^Back at the first match\. Match 1 of 7/)
        assert.equal(await taken('g', { ctrlKey: true, shiftKey: true }), true)
        await status('7 of 7 in loaded messages')
        await act('Next match')
        await status('1 of 7 in loaded messages')
        await landed('willow')

        // Options work by keyboard and say their state.
        await button('Whole words').press('Enter')
        await status('1 of 4 in loaded messages')
        assert.equal(await button('Whole words').getAttribute('aria-pressed'), 'true')
        await button('Match case').press('Enter')
        await status('1 of 1 in loaded messages')
        await capture('options')
        await button('Whole words').press('Enter')
        await button('Match case').press('Enter')
        await status('1 of 7 in loaded messages')

        // Matches in code, in a wide table, in closed tools, in closed delegated work and in the titles of links.
        for (const [words, count] of [['cedar', 2], ['juniper', 1], ['lantern', 1], ['ferry runs', 1], ['tide', 1], ['egret', 1]]) {
            await field.fill(words)
            await status('1 of ' + count + ' in loaded messages')
            await landed(words)
            await capture(words.split(' ')[0])
        }
        // The titles are listed only while one holds the match, and a link's address is not searched.
        await field.fill('tide')
        await landed('tide')
        await button('Review 2 links').click()
        await page.getByRole('button', { name: /^Review Sample tide table at / }).locator('[data-find=current]').waitFor()
        await button('Close link review').click()
        await field.fill('heron')
        await status('No matches in loaded messages')
        assert.equal(await page.getByText('Sample tide table', { exact: true }).count(), 0)
        await field.fill('cedar')
        await status('1 of 2 in loaded messages')
        await field.press('Enter')
        await landed('cedar')
        const reply = page.locator('[data-row]').filter({ has: page.locator('[data-find=current]') })
        await reply.getByRole('button', { name: 'Open full screen' }).click()
        await act('Wrap lines')
        await page.waitForFunction(() => {
            const at = document.querySelector('[data-testid=code-horizontal] [data-find=current]')?.getBoundingClientRect()
            return at && at.left >= 0 && at.right <= innerWidth && at.top >= 0 && at.bottom <= innerHeight
        })
        await capture('code')
        assert.equal(await taken('f', { ctrlKey: true }), false, 'a dialog leaves the key to the browser')
        await page.keyboard.press('Escape')
        await page.getByTestId('code-source').waitFor({ state: 'detached' })
        await status('2 of 2 in loaded messages')
        await field.fill('ferry runs')
        await status('1 of 1 in loaded messages')
        await landed('ferry runs')
        assert.equal(await button('2 tool calls').getAttribute('aria-expanded'), 'true')
        await button('Hide details for Asked ' + host.other.name).waitFor()
        await field.fill('nothing like this')
        await status('No matches in loaded messages')
        assert.equal(await spoken(), 'No matches for nothing like this in loaded messages')
        await capture('none')

        // Earlier messages go in above, and the current match stays the one it was.
        await field.fill('willow')
        await status('1 of 7 in loaded messages')
        const held = await current.evaluate(node => node.closest('[data-row]').dataset.row)
        host.read.length = 0
        await act('Search earlier messages')
        await status('5 of 11 in loaded messages')
        await landed('willow')
        assert.equal(await current.evaluate(node => node.closest('[data-row]').dataset.row), held)
        // The sample's event stream ends at once, so a reconnect can refresh the last page at any time.
        const refreshes = host.read.filter(({ query }) => query.from)
        assert.ok(refreshes.every(({ count }) => count <= 52), JSON.stringify(refreshes))
        assert.deepEqual(host.read.filter(read => !refreshes.includes(read)).map(({ query }) => Object.keys(query).join()),
            ['before,limit'])
        await act('Search earlier messages')
        await act('Search earlier messages')
        await status('15 of 21')
        assert.equal(await button('Search earlier messages').count(), 0)
        assert.ok(await focused(button('Next match')), 'the button that is gone hands the focus on')
        await field.press('Enter')
        for (let step = 0; step < 6; step++) await field.press('Enter')
        await status('1 of 21')
        await landed('willow')

        // Reload reads one page, however much is held.
        host.read.length = 0
        await act('Reload conversation')
        await page.waitForFunction(() => !document.querySelector('[aria-disabled=true][aria-label="Next match"]'))
        await status('1 of 21')
        assert.ok(host.read.length && host.read.every(({ count }) => count <= 52), JSON.stringify(host.read))

        // Ctrl+Enter goes to the message, and Escape anywhere in the conversation closes the bar.
        await field.press('Control+Enter')
        await bar.waitFor({ state: 'detached' })
        assert.ok(await page.evaluate(() => /willow/i.test(document.activeElement.textContent) &&
            !!document.activeElement.closest('[data-row]')))
        assert.equal(await page.locator('[data-find]').count(), 0)
        await act('Find in conversation')
        await status('1 of 21')
        assert.equal(await field.inputValue(), 'willow')
        await button('Next match').focus()
        await page.keyboard.press('Escape')
        await bar.waitFor({ state: 'detached' })
        assert.ok(await focused(button('Find in conversation')))

        // Another conversation starts without the words.
        await act('Find in conversation')
        await bar.waitFor()
        if (narrow) await act('Back to chats')
        await page.getByRole('button', { name: /Short sample/ }).first().click()
        await page.getByTestId('chat-history').getByText('A short sample chat.').waitFor()
        assert.equal(await bar.count(), 0)
        assert.equal(await taken('f', { ctrlKey: true }), true)
        await bar.waitFor()
        assert.equal(await field.inputValue(), '')
        await field.fill('sample')
        await status('1 of 1')
        assert.equal(await button('Jump to latest').count(), 0, 'a chat that fits has nowhere to jump')

        // Message search takes the key everywhere else.
        assert.equal(await taken('F', { ctrlKey: true, shiftKey: true }), true)
        const search = page.getByRole('textbox', { name: 'Search messages', exact: true })
        await search.waitFor()
        assert.ok(await focused(search))
        await capture('chat-search')
        await button('Settings').click()
        await page.getByRole('heading', { name: 'You', exact: true }).waitFor()
        assert.equal(await taken('f', { ctrlKey: true }), true)
        await search.waitFor()
        assert.ok(await focused(search))

        // An old link holds everything after it. A refresh still reads one page.
        await search.fill('part 3')
        host.read.length = 0
        await search.press('Enter')
        await page.getByRole('button', { name: /Is part 3 of the trail open/ }).click()
        await bar.waitFor()
        assert.equal(await field.inputValue(), 'part 3')
        await page.getByText('Selected message', { exact: true }).waitFor()
        assert.ok(host.read[0].count > 170, 'the first read reaches from the old turn to the newest')
        host.read.length = 0
        for (let time = 1; time < 4; time++) {
            host.add('Refreshed ' + time)
            await act('Reload conversation')
            while (host.read.length < time) await page.waitForTimeout(20)
        }
        assert.ok(host.read.every(({ count, query }) => query.from && count <= 54), JSON.stringify(host.read))
        await page.getByText('Selected message', { exact: true }).waitFor()
        await button('Find in conversation').click()
        await field.fill('refreshed')
        await status('1 of 3 in loaded messages')
        await act('Jump to latest')
        host.read.length = 0
        await act('Reload conversation')
        while (!host.read.length) await page.waitForTimeout(20)
        assert.ok(host.read.every(({ count }) => count <= 54), JSON.stringify(host.read))
        assert.deepEqual(host.errors, [])
    } catch (error) {
        console.error(width, theme, host.errors, host.read, (await page.locator('body').innerText()).slice(0, 900))
        if (process.env.DROVER_FIND_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_FIND_SHOTS, `failed-${width}-${theme}.png`) })
        throw error
    }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkFind(browser)
        console.log('Find passed at 360 and 1280 px, dark and light.')
    } finally {
        await browser.close()
    }
}
