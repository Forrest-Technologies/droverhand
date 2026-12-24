// Standalone offline proof. Run npm run browser, then node browser/appearance.mjs.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { join } from 'node:path'
import { mkdir } from 'node:fs/promises'
import day from '../assets/daybreak.json' with { type: 'json' }
import { client } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'
import { sampleShell } from './sampleShell.mjs'

const sample = { ...day, id: 'sample-midnight', group: 'expressive', name: 'Sample midnight',
    intent: 'High contrast text with blue accents.', dark: structuredClone(day.dark), light: structuredClone(day.light) }
sample.dark.color.text = '#ffffff'
sample.light.color.text = '#000000'
const record = theme => ({ id: theme.id, name: theme.name, file: JSON.stringify(theme), source: 'Sample extension' })
const long = { ...record({ ...sample, id: 'sample-long', name: 'Sample theme name for narrow screens',
    intent: 'Sample description '.repeat(6).trim() }), source: 'Sample extension ' + 'with a long name '.repeat(4).trim() }
const space = { id: randomUUID(), kind: 'team', name: 'Sample space', slug: 'sample', role: 'member' }
const other = { ...space, id: randomUUID(), name: 'Sample second space', slug: 'other' }
const person = { userId: randomUUID(), displayName: 'Sample member', email: 'member@example.test', spaces: [space, other] }
const bot = { id: randomUUID(), name: 'Sample writer', handle: 'sample-writer', status: 'ready', model: 'sample' }
const thread = { id: randomUUID(), botId: bot.id, isMain: true, lastActivityAt: '2026-12-19T11:00:00Z' }
const words = 'Sample reply in the conversation.'
const out = process.env.DROVER_APPEARANCE_SCREENSHOTS
if (out) await mkdir(out, { recursive: true })
const shell = await sampleShell(join(client, 'dist/browser'))
const policy = await contentSecurityPolicy()
const server = createServer((req, res) => {
    res.setHeader('Content-Security-Policy', policy)
    const path = new URL(req.url, 'http://localhost').pathname
    if (shell(req, res, path)) return
    const reply = (body, status = 200) => {
        res.writeHead(status, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify(body))
    }
    if (path === '/api/session') return reply(person)
    if (path === '/api/antiforgery') {
        res.setHeader('Set-Cookie', 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Lax')
        return reply(null, 204)
    }
    if (path.endsWith('/bots')) return reply([bot])
    if (path.endsWith('/threads')) return reply([thread])
    if (path.endsWith('/main-thread') || path.endsWith(thread.id)) return reply(thread)
    if (path.endsWith('/messages/page')) return reply({ hasEarlier: false, messages: [
        { id: randomUUID(), role: 'assistant', createdAt: thread.lastActivityAt, position: 1,
            parts: [{ kind: 'text', text: words }] },
    ] })
    if (path.endsWith('/models')) return reply({ botModel: bot.model, botModelName: 'Sample model', models: [] })
    if (path.endsWith('/seen')) return reply(null, 204)
    if (path.endsWith('/skill-proposals')) return reply({ proposals: [] })
    return reply([])
})
const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
    const origin = 'http://127.0.0.1:' + server.address().port
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({ viewport: { width, height: 880 }, colorScheme, serviceWorkers: 'block' })
            try {
                await check(await context.newPage(), origin, width, colorScheme)
                console.log('Appearance passed', width, colorScheme)
            } finally {
                await context.close()
            }
        }
    }
} finally {
    await browser.close()
    server.close()
}

async function check(page, origin, width, colorScheme) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const panel = page.getByTestId('appearance')
    const button = name => page.getByRole('button', { name, exact: true, disabled: false })
    const act = name => width === 360 ? button(name).click() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const text = name => panel.getByText(name, { exact: true })
    const option = sample.name + ', Sample extension'
    const pressed = name => button(name).getAttribute('aria-pressed')
    const account = { themeId: day.id, mode: 'system', accent: 'green', liveness: 'trail' }
    let themes = []
    let held
    let failThemes = false
    let failAccount = false
    let failSave = true
    const writes = []
    await page.route('**/api/account/appearance', async route => {
        if (route.request().method() === 'GET') return route.fulfill({ status: failAccount ? 503 : 200, json: account })
        writes.push(route.request().postDataJSON())
        if (failSave) return route.fulfill({ status: 503, json: {} })
        Object.assign(account, writes.at(-1))
        return route.fulfill({ status: 204 })
    })
    await page.route('**/spaces/*/themes', async route => {
        await held?.promise
        return route.fulfill({ status: failThemes ? 503 : 200, json: themes })
    })
    const open = async () => {
        await page.goto(origin)
        await act('Settings')
        await button('Choose theme').waitFor()
    }
    async function fit(state) {
        const problems = await panel.evaluate(root => [...root.querySelectorAll('*')].flatMap(node => {
            const box = node.getBoundingClientRect()
            if (!box.width || !box.height) return []
            if (box.left < -1 || box.right > innerWidth + 1 ||
                (node.matches('[role=button],[role=switch]') && box.height < 44) ||
                (node.childElementCount === 0 && node.textContent && node.scrollWidth > node.clientWidth + 1)) {
                return [node.outerHTML.slice(0, 240)]
            }
            return []
        }))
        assert.deepEqual(problems, [], [width, colorScheme, state, ...problems].join(' '))
        if (out) {
            const anchor = state === 'reading' ? text('Message text size')
                : state === 'save-failed' ? button('Save for account') : text('Appearance')
            await anchor.evaluate(node => node.scrollIntoView({ block: 'start' }))
            await page.screenshot({ path: join(out, [width, colorScheme, state].join('-') + '.png') })
        }
    }
    await open()
    assert.equal(await pressed('Green'), 'true')
    held = Promise.withResolvers()
    await act('Choose theme')
    await text('Loading themes…').waitFor()
    await fit('loading')
    held.resolve()
    await text('No extension themes available.').waitFor()
    assert.equal(await text('Professional').count(), 0)
    await fit('empty')
    await alternate('Hide themes')
    failThemes = true
    await act('Choose theme')
    await button('Try again').waitFor()
    await fit('failed')
    failThemes = false
    themes = [{ ...record(sample), id: 'sample-bad', file: '{}' }, record(sample), long]
    await alternate('Try again')
    await button(option).waitFor()
    await text('Professional').waitFor()
    await text('Expressive').waitFor()
    await fit('groups')
    const minis = panel.getByTestId('theme-miniature')
    await button('Front Office').waitFor()
    assert.equal(await minis.count(), 4)
    assert.ok(await minis.evaluateAll(items => items.every(item => item.getAttribute('aria-hidden') === 'true' &&
        !item.querySelector('[tabindex="0"]') && !item.getAnimations({ subtree: true }).length)))
    const colors = () => minis.evaluateAll(items => items.map(item => getComputedStyle(item).backgroundColor))
    const initial = await colors()
    await act(colorScheme === 'dark' ? 'Light' : 'Dark')
    const changed = await colors()
    assert.ok(initial.every((bg, i) => bg !== changed[i]))
    await alternate('System')
    await button(day.name).press('Escape')
    await button('Choose theme').and(page.locator(':focus')).waitFor()
    await alternate('Choose theme')
    await button(option).waitFor()
    await button(day.name).press('ArrowDown')
    assert.ok(await button(option).evaluate(node => node === document.activeElement))
    await alternate(option)
    await text('Back to Daybreak').waitFor()
    await fit('preview')
    await act('Discard')
    assert.equal(await pressed('Green'), 'true')
    await act('Choose theme')
    await act(option)
    await alternate('Save on this device')
    await text('Saved on this device').waitFor()
    assert.deepEqual(writes, [])
    await act('Back to Daybreak')
    assert.equal(await pressed('Green'), 'true')
    await act('Discard')
    await open()
    await text('Saved on this device').waitFor()
    assert.equal(await text('Back to Daybreak').count(), 0)
    themes = []
    await act('Choose theme')
    await text('This theme isn’t available here. You’re seeing Daybreak.').waitFor()
    await alternate('Hide themes')
    await act('Use account theme')
    await button('Green').waitFor()
    await act('Text and motion')
    const motion = page.getByRole('switch', { name: 'Animate working bots' })
    await act('Preview motion')
    await button('Stop preview').waitFor()
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await button('Stop preview').waitFor({ state: 'hidden' })
    await text('Your device keeps motion off.').waitFor()
    assert.ok(await motion.isDisabled())
    await act('200%')
    const sampleWords = text('This is how a message will look in your chats.')
    const size = item => item.evaluate(node => getComputedStyle(node).fontSize)
    assert.equal(await size(sampleWords), '32px')
    await fit('reading')
    await page.emulateMedia({ reducedMotion: 'no-preference' })
    await button('Preview motion').waitFor()
    await motion.press('Space')
    assert.equal(await motion.getAttribute('aria-checked'), 'false')
    await act('Black')
    await alternate('Orange')
    await act('Save for account')
    await text('Couldn’t save this theme. Your preview is still here. Try saving again.').waitFor()
    assert.equal(await pressed('200%'), 'true')
    await fit('save-failed')
    failSave = false
    await page.evaluate(() => {
        const set = Storage.prototype.setItem
        Storage.prototype.setItem = function (key, value) {
            if (key.endsWith(':reading')) {
                Storage.prototype.setItem = set
                throw new Error('Sample write failure')
            }
            return set.call(this, key, value)
        }
    })
    await alternate('Save for account')
    await text('Theme saved. Couldn’t save text and motion on this device. Try saving again.').waitFor()
    await act('Save on this device')
    await button('Discard').waitFor({ state: 'hidden' })
    const expected = { themeId: day.id, mode: 'black', accent: 'orange', liveness: 'trail' }
    assert.deepEqual(writes, [expected, expected])
    await open()
    await act('Text and motion')
    assert.equal(await pressed('200%'), 'true')
    assert.equal(await motion.getAttribute('aria-checked'), 'false')
    await act('Sample second space')
    await act('Settings')
    await act('Text and motion')
    assert.equal(await pressed('100%'), 'true')
    await page.goto(origin)
    if (width === 360) await page.getByRole('button', { name: /^Sample writer,/ }).click()
    assert.equal(await size(page.getByText(words, { exact: true })), '32px')
    failAccount = true
    await open()
    await button('Try again').waitFor()
    failAccount = false
    await alternate('Try again')
    await button('Orange').and(page.locator('[aria-pressed=true]')).waitFor()
    assert.equal(await pressed('Orange'), 'true')
    assert.deepEqual(errors, [])
}
