// Standalone offline proof. Run after npm run browser.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { contrast } from '../src/themeColor.ts'
import { client, shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const origin = 'https://sample.example.test'
const policy = await contentSecurityPolicy()
const space = { id: randomUUID(), name: 'Sample team', slug: 'sample', role: 'owner', kind: 'team' }
const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
const bots = ['Planner', 'Scout', 'Archivist', 'Reviewer', 'Builder', 'Editor'].map((name, index) => ({
    id: '00000' + index + randomUUID().slice(6), name: 'Sample ' + name, handle: name.toLowerCase(),
    status: 'active', model: 'sample-planner',
    avatar: index === 1 ? { character: { family: 'sprout', color: 'coral', expression: 'happy', tilt: 'level' } } : {},
}))
const createdAt = '2026-12-18T12:00:00Z'
const threads = bots.map(bot => ({
    id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: createdAt,
}))
const firstRun = randomUUID()
const lastRun = randomUUID()
const messages = [
    'Can you check the trail reports for the weekend?',
    'The trail report is missing the latest observations. I can check the weather station and the ranger log for you.',
    'Please check both sources.',
    ['trail__list_stations', 'weather__station_readings', 'ranger__read_log'],
    ['weather__station_readings', 'ranger__read_log', 'trail__list_closures', 'reports_find'],
    'I checked again. The **northern trail is closed** through Sunday after the recent storm. The ranger log confirms the closure and the weather station reports more rain upstream.\n\nThe **southern loop is open**. I can add the latest trail conditions to the weekend report.',
].map((text, i) => ({
    id: randomUUID(), threadId: threads[0].id, role: i === 0 || i === 2 ? 'user' : 'assistant',
    createdAt, position: i + 1, runId: i < 2 ? firstRun : lastRun, authorUserId: user.userId, runPrincipalUserId: user.userId,
    parts: typeof text === 'string' ? [{ kind: 'text', text }] :
        text.map(toolName => ({ kind: 'tool_call', toolCallId: randomUUID(), toolName })),
}))

async function checkText(words) {
    const { fill, ink, opacity } = await words.evaluate(node => {
        let fill
        let opacity = 1
        for (let el = node; el; el = el.parentElement) {
            const style = getComputedStyle(el)
            opacity *= Number(style.opacity)
            if (!fill && style.backgroundColor !== 'rgba(0, 0, 0, 0)') fill = style.backgroundColor
        }
        return { fill, ink: getComputedStyle(node).color, opacity }
    })
    assert.equal(opacity, 1)
    assert.ok(contrast(hex(ink), hex(fill)) >= 4.5, ink + ' on ' + fill)
    return hex(ink)
}

async function exercise(page, width, mode, fresh) {
    page.setDefaultTimeout(5000)
    const roster = bots.map(bot => ({ ...bot }))
    const errors = []
    page.on('pageerror', error => errors.push(error))
    await page.route('**/*', route => {
        const req = route.request()
        const url = new URL(req.url())
        assert.equal(url.origin, origin)
        const path = url.pathname
        if (req.isNavigationRequest() || shellFiles.includes(path.slice(1))) return route.fulfill({
            path: join(client, 'dist/browser', req.isNavigationRequest() ? 'index.html' : path.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        const reply = json => route.fulfill({ json })
        if (path === '/api/session') return reply(user)
        if (path === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (path.endsWith('/appearance') && fresh) return route.fulfill({ status: 404, json: {} })
        if (path.endsWith('/appearance')) return reply({
            themeId: 'daybreak', mode, accent: mode === 'black' ? 'orange' : 'theme', liveness: 'trail-ticker',
        })
        if (path.endsWith('/bots')) return reply(roster)
        if (path.endsWith('/pin')) {
            assert.equal(req.method(), 'PUT')
            const bot = roster.find(b => path.endsWith('/bots/' + b.id + '/pin'))
            bot.pinnedAt = req.postDataJSON().pinned ? createdAt : null
            return reply({ pinnedAt: bot.pinnedAt })
        }
        if (path.endsWith('/threads')) return reply(threads)
        if (path.endsWith('/messages/page')) return reply({ messages, hasEarlier: false })
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path.endsWith('/stream')) return route.fulfill({ contentType: 'text/event-stream', body: ': sample\n\n' })
        if (path.endsWith('/skill-proposals')) return reply({ proposals: [] })
        for (const thread of threads) {
            if (path.endsWith(thread.id) || path.endsWith(thread.botId + '/main-thread')) return reply(thread)
        }
        return reply([])
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const capture = async name => {
        assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth))
        if (process.env.DROVER_READING_SHOTS) await page.screenshot({
            path: join(process.env.DROVER_READING_SHOTS, [fresh ? 'office-' + name : name, width, mode].join('-') + '.png'),
        })
    }
    await page.goto(origin + '/crew')
    const chat = button('Chat with Sample Planner')
    await chat.waitFor()
    await page.getByText('sample-planner', { exact: true }).first().waitFor()
    await capture('crew')
    await checkText(page.getByText('sample-planner', { exact: true }).first())
    for (const bot of bots.slice(0, 4)) {
        const control = button('Chat with ' + bot.name)
        const words = control.getByText('Chat', { exact: true })
        await words.waitFor()
        const ink = await checkText(words)
        const icon = await control.locator('feFlood').getAttribute('flood-color')
        assert.equal(icon.toLowerCase(), ink)
        assert.ok(await words.evaluate(node => node.clientWidth >= node.scrollWidth && node.clientHeight > 0))
    }
    if (width === 360) await chat.tap()
    else if (mode === 'light') await chat.press('Enter')
    else {
        await chat.hover()
        await page.mouse.down()
        await checkText(chat.getByText('Chat', { exact: true }))
        await page.mouse.up()
    }
    const strong = page.getByText('northern trail is closed', { exact: true })
    await strong.waitFor()
    assert.equal(await strong.evaluate(node => getComputedStyle(node).fontWeight), '700')
    const history = page.getByTestId('chat-history')
    assert.ok(!(await history.innerText()).includes('**'))
    const group = button('7 tool calls')
    const call = page.getByText('weather__station_readings', { exact: true })
    assert.equal(await call.count(), 0)
    await page.getByTestId('chat-composer').waitFor()
    await button('Chat settings, model Sample model').waitFor()
    await capture('chat')
    const send = button('Send')
    assert.ok(await send.isDisabled())
    const icon = await send.locator('feFlood').getAttribute('flood-color')
    const fill = await send.evaluate(node => getComputedStyle(node).backgroundColor)
    assert.ok(contrast(icon, hex(fill)) >= 4.5)
    const actions = page.getByRole('button', { name: /^Message actions,/ })
    const collapsedCount = await actions.count()
    await group.press('Enter')
    await call.first().waitFor()
    assert.equal(await call.count(), 2)
    assert.equal(await actions.count(), collapsedCount + 2)
    assert.equal(await group.getAttribute('aria-expanded'), 'true')
    if (width === 360) await group.tap()
    else await group.click()
    await call.first().waitFor({ state: 'hidden' })
    if (fresh) {
        const composer = page.getByTestId('chat-composer')
        const model = button('Chat settings, model Sample model')
        const strip = history.locator('[data-actions=message]').last()
        const opacity = () => strip.evaluate(node => getComputedStyle(node).opacity)
        await page.mouse.move(1, 1)
        if (width === 360) {
            assert.equal(await opacity(), '1')
            await actions.last().tap()
        } else {
            assert.equal(await opacity(), '0')
            await strong.hover()
            assert.equal(await opacity(), '1')
            await page.mouse.move(1, 1)
            await actions.last().focus()
            assert.equal(await opacity(), '1')
            await actions.last().press('Shift+F10')
        }
        await button('Close message').waitFor()
        await capture('message')
        await button('Edit reply in place').press('Enter')
        const edit = page.getByLabel('Message text', { exact: true })
        await edit.fill('Sample wording under review')
        await page.keyboard.press('Escape')
        await button('Edit reply in place').press('Enter')
        assert.equal(await edit.inputValue(), 'Sample wording under review')
        await button('Back to message').click()
        await button('Delete reply').press('Enter')
        await button('Back to message').press('Enter')
        await button('Ask for another reply').waitFor()
        await button('Close message').press('Enter')
        await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.startsWith('Message actions,'))
        await composer.fill('Add the latest trail conditions to the weekend report.')
        assert.ok(await send.isEnabled())
        const ink = await send.locator('feFlood').getAttribute('flood-color')
        const background = await send.evaluate(node => getComputedStyle(node).backgroundColor)
        assert.ok(contrast(ink, hex(background)) >= 7)
        const bounds = await send.boundingBox()
        assert.ok(bounds.width >= 44 && bounds.height >= 44 && bounds.x + bounds.width <= width)
        assert.ok(await model.evaluate(node => !!node.parentElement.querySelector('[aria-label=Send]')))
        if (width < 1000) await checkMetrics(strong, ['16px', '26px'])
        await button('Jump to latest').waitFor({ state: 'hidden' })
        await capture('draft')
        if (width === 360) await model.tap()
        else await model.press('Enter')
        await button('Close').waitFor()
        await capture('model')
        await page.keyboard.press('Escape')
        await model.waitFor()
        assert.match(await composer.inputValue(), /latest trail conditions/)
        if (width >= 800) {
            await button('Search messages').press('Enter')
            const search = page.getByRole('textbox', { name: 'Search messages', exact: true })
            await search.fill('Sample Scout')
            await search.press('Escape')
            await button('Search messages').waitFor()
            assert.ok(await button('Search messages').evaluate(node => node === document.activeElement))
        }
        await composer.fill('')
    }
    if ((fresh && width === 1280) || width === 2000) {
        await checkChatWidth(page, fresh, capture)
        await strong.waitFor()
    } else {
        assert.equal(await page.getByRole('button', { name: /^Chat width,/ }).count(), 0)
    }
    if (width >= 1000) {
        await checkMetrics(strong, fresh ? ['17px', '27px'] : ['19px', '29px'])
        const pane = await history.boundingBox()
        assert.equal(pane.width, fresh ? 776 : width === 2000 ? 1100 : 960)
        const composer = page.getByTestId('chat-composer')
        const frame = await composer.evaluate(input => {
            let node = input
            while (node && !node.querySelector('[aria-label=Send]')) node = node.parentElement
            return node.parentElement.getBoundingClientRect().toJSON()
        })
        assert.equal(frame.x - pane.x, 28)
        assert.equal(pane.width - frame.width, 56)
        await page.evaluate(() => {
            navigator.clipboard.writeText = async value => { window.sampleCopy = value }
        })
        const copy = button('Copy').last()
        await copy.press('Enter')
        await page.getByText('Copied', { exact: true }).waitFor()
        assert.equal(await page.evaluate(() => window.sampleCopy), messages.at(-1).parts[0].text)
        await page.evaluate(() => {
            navigator.clipboard.writeText = async () => { throw new Error('Unavailable') }
        })
        await copy.click()
        await page.getByText('Can’t copy here. Select the text to copy it manually.').waitFor()
        await composer.fill('Sample unsent note')
        await button('Collapse sidebar').press('Space')
        if (fresh) {
            for (const name of ['Chats', 'Jump', 'More', 'Settings']) await button(name).waitFor()
            await capture('collapsed')
            await button('More').press('Enter')
            for (const name of ['Projects', 'Files', 'Pages', 'Knowledge', 'Crew', 'Skills', 'Connections', 'Computers'])
                await button(name).waitFor()
            await capture('collapsed-menu')
            await page.keyboard.press('Escape')
            await button('Projects').waitFor({ state: 'detached' })
            assert.ok(await button('More').evaluate(node => node === document.activeElement))
            await button('Chats').press('Enter')
            await button('Collapse sidebar').waitFor()
            assert.ok(await button('Chats').evaluate(node => node === document.activeElement))
            await button('Collapse sidebar').press('Space')
        }
        await button('Show sidebar').click()
        assert.equal(await composer.inputValue(), 'Sample unsent note')
        await composer.fill('')
        await button('Settings').click()
        await button('Chat on this device').click()
        await button('Roomy').press('Enter')
        await page.locator('[aria-label="Roomy"][aria-pressed="true"]').waitFor()
        if (fresh) {
            const modelBar = page.getByRole('switch', { name: 'Show conversation status bar' })
            await modelBar.press('Space')
            await page.locator('[aria-label="Show conversation status bar"][aria-checked="false"]').waitFor()
        }
        await button('Close chat preferences').click()
        await page.goto(origin + '/chats/' + threads[0].id)
        await strong.waitFor()
        if (fresh) {
            await button('Chat settings').press('Enter')
            await button('Close').click()
            assert.equal(await button('Chat settings, model Sample model').count(), 0)
        }
        await page.waitForFunction(() => document.querySelector('[data-testid=chat-history]').getBoundingClientRect().left >= 340)
        assert.equal((await history.boundingBox()).width, fresh ? 776 : width === 1280 ? 940 : 1100)
    }
    if (fresh && (width === 360 || width === 1280)) {
        await page.goto(origin + '/chats')
        const main = page.getByRole('button', { name: /^Sample Planner,/ })
        await main.press('Shift+F10')
        await button('Pin bot').press('Enter')
        const tile = button('Pinned, Sample Planner')
        await tile.waitFor()
        assert.equal(await main.count(), 0)
        assert.ok(await tile.evaluate(node => node === document.activeElement))
        await page.reload()
        await tile.waitFor()
        await capture('pinned')
        const single = await tile.boundingBox()
        if (width === 360) await tile.press('Shift+F10')
        else await tile.click({ button: 'right' })
        await button('Unpin bot').press('Enter')
        await main.waitFor()
        assert.equal(await tile.count(), 0)
        if (width === 360) assert.ok(await main.evaluate(node => node === document.activeElement))

        // Five pins leave a partial last row on both the phone and the desktop sidebar.
        for (const bot of roster.slice(0, 5)) bot.pinnedAt = createdAt
        await page.reload()
        await button('Pinned, Sample Builder').waitFor()
        const tiles = page.getByRole('button', { name: /^Pinned, / })
        const boxes = await tiles.evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().toJSON()))
        assert.equal(boxes.length, 5)
        const rows = Map.groupBy(boxes, box => box.y)
        assert.equal(rows.size, 2)
        for (const row of rows.values()) {
            const cell = single.width / row.length
            row.forEach((box, i) => {
                assert.ok(Math.abs(box.x - (single.x + i * cell)) < 1)
                assert.ok(Math.abs(box.width - cell) < 1)
            })
        }
        await capture('wrapped')

        // A short viewport moves the measured header into the list, remounting its tiles.
        for (const height of width === 360 ? [330, 470] : [330]) {
            await page.setViewportSize({ width, height })
            roster.forEach((bot, index) => {
                bot.pinnedAt = height === 470 && index > 0 && index < 5 ? createdAt : null
            })
            await page.goto(origin + '/chats')
            await main.press('Shift+F10')
            await button('Pin bot').press('Enter')
            await tile.waitFor()
            await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() =>
                requestAnimationFrame(() => requestAnimationFrame(() => resolve())))))
            assert.ok(await tile.evaluate(node => node === document.activeElement), 'pin focus at ' + height)
            await page.keyboard.press('Shift+F10')
            await button('Unpin bot').press('Enter')
            await main.waitFor()
            assert.ok(await main.evaluate(node => node === document.activeElement), 'unpin focus at ' + height)
        }
    }
    assert.deepEqual(errors, [])
}

async function checkChatWidth(page, fresh, capture) {
    const button = name => page.getByRole('button', { name, exact: true })
    const history = page.getByTestId('chat-history')
    const composer = page.getByTestId('chat-composer')
    const pane = await history.boundingBox()
    await composer.fill('Sample unsent note')
    const menu = button('Chat width, Standard')
    assert.equal((await menu.innerText()).trim(), '')
    assert.equal(await menu.locator('feFlood').getAttribute('flood-color'),
        await button('Find in conversation').locator('feFlood').getAttribute('flood-color'))
    await menu.press('Enter')
    await page.getByText('Chat width', { exact: true }).waitFor()
    assert.equal(await button('Standard').getAttribute('aria-pressed'), 'true')
    await capture('width-menu')
    await page.keyboard.press('Escape')
    await button('Standard').waitFor({ state: 'detached' })
    assert.ok(await menu.evaluate(node => node === document.activeElement))
    await menu.click()
    if (fresh) {
        // A refused write should leave the old selection in place and allow retry.
        await page.evaluate(() => {
            const set = Storage.prototype.setItem
            Storage.prototype.setItem = function (key, value) {
                if (key === 'drover.chat.typing.v1') {
                    Storage.prototype.setItem = set
                    throw new Error('Sample storage failure')
                }
                return set.call(this, key, value)
            }
        })
        await button('Wide').click()
        await page.getByText(/Couldn’t access chat preferences/).waitFor()
        assert.equal(await button('Standard').getAttribute('aria-pressed'), 'true')
        await capture('width-retry')
    }
    const original = await composer.boundingBox()
    await button('Wide').click()
    await button('Chat width, Wide').waitFor()
    const wide = (await history.boundingBox()).width
    assert.equal(wide, fresh ? 1004 : 1300)
    assert.equal((await composer.boundingBox()).width - original.width, wide - pane.width)
    await capture('width-wide')
    await button('Chat width, Wide').press('Space')
    assert.equal(await button('Wide').getAttribute('aria-pressed'), 'true')
    await button('Full width').press('Enter')
    await button('Chat width, Full width').waitFor()
    assert.equal((await history.boundingBox()).width, fresh ? 1004 : 1680)
    assert.equal(await composer.inputValue(), 'Sample unsent note')
    await capture('width-full')
    await composer.fill('')
    await page.reload()
    await button('Chat width, Full width').waitFor()
    await button('Settings').click()
    await button('Chat on this device').click()
    assert.equal(await button('Full width').getAttribute('aria-pressed'), 'true')
    await button('Standard').click()
    await page.locator('[aria-label="Standard"][aria-pressed="true"]').waitFor()
    await button('Close chat preferences').click()
    await page.goto(origin + '/chats/' + threads[0].id)
    await menu.waitFor()
}

async function checkMetrics(strong, expected) {
    const metrics = await strong.evaluate(node => {
        const style = getComputedStyle(node.parentElement)
        return [style.fontSize, style.lineHeight]
    })
    assert.deepEqual(metrics, expected)
}

function hex(rgb) {
    assert.match(rgb, /^rgb\(/)
    return '#' + rgb.match(/\d+/g).map(value => Number(value).toString(16).padStart(2, '0')).join('')
}

const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    const cases = [
        { fresh: true, widths: [360, 820, 1280], modes: ['dark', 'light'] },
        { fresh: false, widths: [360, 1280, 2000], modes: ['dark', 'light', 'black'] },
    ]
    for (const { fresh, widths, modes } of cases) for (const width of widths) for (const mode of modes) {
        const context = await browser.newContext({
            viewport: { width, height: width === 2000 ? 1144 : 800 }, hasTouch: width === 360,
            colorScheme: mode === 'light' ? 'light' : 'dark', reducedMotion: 'reduce', serviceWorkers: 'block',
        })
        try {
            await exercise(await context.newPage(), width, mode, fresh)
            console.log('Reading and Crew passed', width, mode)
        } finally {
            await context.close()
        }
    }
} finally {
    await browser.close()
}
