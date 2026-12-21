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

async function exercise(page, width, mode) {
    page.setDefaultTimeout(5000)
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
        if (path.endsWith('/appearance')) return reply({
            themeId: 'daybreak', mode, accent: mode === 'black' ? 'orange' : 'theme', liveness: 'trail-ticker',
        })
        if (path.endsWith('/bots')) return reply(bots)
        if (path.endsWith('/threads')) return reply(threads)
        if (path.endsWith('/messages/page')) return reply({ messages, hasEarlier: false })
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path.endsWith('/stream')) return route.fulfill({ contentType: 'text/event-stream', body: ': sample\n\n' })
        for (const thread of threads) {
            if (path.endsWith(thread.id) || path.endsWith(thread.botId + '/main-thread')) return reply(thread)
        }
        return reply([])
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const capture = async name => {
        assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth))
        if (process.env.DROVER_READING_SHOTS) await page.screenshot({
            path: join(process.env.DROVER_READING_SHOTS, [name, width, mode].join('-') + '.png'),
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
    if (width >= 1000) {
        const metrics = await strong.evaluate(node => {
            const style = getComputedStyle(node.parentElement)
            return [style.fontSize, style.lineHeight]
        })
        assert.deepEqual(metrics, ['19px', '29px'])
        const pane = await history.boundingBox()
        assert.equal(pane.width, width === 2000 ? 1100 : 960)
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
        await button('Show sidebar').click()
        assert.equal(await composer.inputValue(), 'Sample unsent note')
        await composer.fill('')
        await button('Settings').click()
        await button('Chat on this device').click()
        await button('Roomy').press('Enter')
        await page.locator('[aria-label="Roomy"][aria-pressed="true"]').waitFor()
        await button('Close chat preferences').click()
        await page.goto(origin + '/chats/' + threads[0].id)
        await strong.waitFor()
        await page.waitForFunction(() => document.querySelector('[data-testid=chat-history]').getBoundingClientRect().left >= 340)
        assert.equal((await history.boundingBox()).width, width === 1280 ? 940 : 1100)
    }
    assert.deepEqual(errors, [])
}

function hex(rgb) {
    assert.match(rgb, /^rgb\(/)
    return '#' + rgb.match(/\d+/g).map(value => Number(value).toString(16).padStart(2, '0')).join('')
}

const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280, 2000]) for (const mode of ['dark', 'light', 'black']) {
        const context = await browser.newContext({
            viewport: { width, height: width === 2000 ? 1144 : 800 }, hasTouch: width === 360,
            colorScheme: mode === 'light' ? 'light' : 'dark', reducedMotion: 'reduce', serviceWorkers: 'block',
        })
        try {
            await exercise(await context.newPage(), width, mode)
            console.log('Reading and Crew passed', width, mode)
        } finally {
            await context.close()
        }
    }
} finally {
    await browser.close()
}
