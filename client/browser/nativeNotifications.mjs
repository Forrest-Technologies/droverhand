// Run after npm run browser. Exercise the shared UI with sample host responses, never a device or push service.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { client, html } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const bundle = await readFile(join(client, 'dist/browser/app.js'), 'utf8')
const policy = await contentSecurityPolicy()
const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const host of ['ios', 'mac', 'android']) {
        for (const width of [360, 1280]) {
            for (const colorScheme of ['dark', 'light']) {
                const page = await browser.newPage({
                    viewport: { width, height: 800 }, colorScheme, serviceWorkers: 'block',
                })
                try {
                    await check(page, host, width, colorScheme)
                    console.log(host, width, colorScheme, 'passed')
                } finally {
                    await page.close()
                }
            }
        }
    }
} finally {
    await browser.close()
}

async function check(page, host, width, scheme) {
    page.setDefaultTimeout(5000)
    const dispatcher = "if (action === 'enableNotifications') return client.enableNotifications();"
    const transport = 'return transport(action, args, onEvent);'
    const platform = '.notificationHost)("web", false)'
    assert.ok(bundle.includes(dispatcher) && bundle.includes(platform) && bundle.includes(transport))
    const app = bundle.replace(dispatcher, 'return globalThis.sampleNotifications(action);')
        .replace(transport, `
            if (action === 'signals') globalThis.sampleSignal = onEvent;
            if (action === 'inbox' && globalThis.sampleChat) {
                globalThis.refreshedChat = globalThis.sampleChat.id;
                return Promise.resolve([globalThis.sampleChat]);
            }
            if (action === 'unifiedPushOptions') return globalThis.sampleNotifications(action);
            ${transport}`)
        .replace(platform, host === 'mac' ? '.notificationHost)("ios", true)' : `.notificationHost)("${host}", false)`)
    const space = { id: randomUUID(), name: 'Sample field team', kind: 'team', role: 'member', slug: 'sample' }
    const session = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample', spaces: [space] }
    const bot = {
        id: randomUUID(), name: 'Sample trail conditions and access reports for the northern section',
        handle: 'sample-scout', status: 'active', model: 'sample-planner', depth: 0,
    }
    const errors = [], actions = [], writes = []
    let notifies = true
    let empty = true
    const loaded = Promise.withResolvers()
    const saved = Promise.withResolvers()
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '/') return route.fulfill({
            contentType: 'text/html', body: html(), headers: { 'Content-Security-Policy': policy },
        })
        if (path === '/app.js') return route.fulfill({ contentType: 'application/javascript', body: app })
        if (path === '/api/session') return reply(session)
        if (path === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (path.endsWith('/appearance')) return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        if (path.endsWith('/signals')) return route.fulfill({ contentType: 'text/event-stream', body: '' })
        if (path.endsWith('/voice/options')) return reply({ listen: {}, speak: {}, live: {}, limits: {} })
        if (path.endsWith('/bots')) return reply(empty ? [] : [bot])
        if (path === `/api/spaces/${space.id}/bots/${bot.id}/notify`) {
            if (request.method() === 'GET') await loaded.promise
            else {
                assert.equal(request.method(), 'PUT')
                writes.push(request.postDataJSON())
                if (writes.length === 1) return reply({ title: 'Sample private failure' }, 503)
                await saved.promise
                notifies = writes.at(-1).notifies
            }
            return reply({ notifies })
        }
        if (path.startsWith('/api/push/') || path.endsWith('/notify')) errors.push(path)
        return reply([])
    })
    let response
    await page.exposeFunction('sampleNotifications', action => {
        if (host === 'android' && action === 'unifiedPushOptions') return { distributors: [] }
        actions.push(action)
        return response.promise
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const dialog = page.getByRole('dialog')
    const use = (locator, keyboard) => keyboard ? locator.press('Enter') : locator.click()
    const keys = scheme === 'dark'
    async function capture(name, words) {
        await dialog.getByText(words, { exact: true }).waitFor()
        assert.doesNotMatch(await dialog.innerText(), /Sample private|browser/)
        assert.ok(await dialog.evaluate(root => [...root.querySelectorAll('[role=button],[role=switch],[dir=auto]')].every(node => {
            const box = node.getBoundingClientRect()
            return box.left >= 0 && box.right <= innerWidth && node.scrollWidth <= node.clientWidth + 1 &&
                (!node.matches('[role=button],[role=switch]') || box.height >= 44)
        })), 'Content must fit in ' + name)
        await page.screenshot({ path: join(client, 'dist/native-notification-proof', [host, width, scheme, name].join('-') + '.png') })
    }
    async function run(label, expected, result) {
        response = Promise.withResolvers()
        if (keys && label !== 'Notifications') {
            await button(label).waitFor()
            await page.keyboard.press('Tab')
            assert.ok(await button(label).evaluate(node => node === document.activeElement), label + ' must be first after Close')
            await page.keyboard.press('Space')
        } else await use(button(label), keys)
        await dialog.getByText(/^(Checking notifications|Turning notifications (on|off))…$/).waitFor()
        assert.equal(await dialog.getByRole('button').count(), 1)
        assert.deepEqual(actions.splice(0), [expected])
        if (label === 'Notifications') await capture('checking', 'Checking notifications…')
        if (result instanceof Error) response.reject(result)
        else response.resolve(result)
    }
    const off = { status: 'off', available: true, permission: 'undetermined', problem: null }
    const on = { ...off, status: 'on', permission: 'granted' }
    const denied = { ...off, permission: 'denied', problem: 'Sample private refusal' }
    const open = state => run('Notifications', 'notifications', state)
    const check = state => run('Check again', 'notifications', state)
    const enable = state => run('Turn on notifications', 'enableNotifications', state)
    const disable = state => run('Turn off notifications', 'disableNotifications', state)

    response = Promise.withResolvers()
    response.resolve(off)
    await page.goto('https://sample.example.test/')
    await capture('welcome', 'Stay updated on your bots')
    assert.deepEqual(actions.splice(0), ['notifications'])
    assert.equal(await dialog.getByRole('button').count(), 2)
    if (width === 360) {
        await use(button('Maybe later'), keys)
        await dialog.waitFor({ state: 'hidden' })
        assert.deepEqual(actions, [])
        assert.equal(await page.evaluate(() => localStorage.getItem('drover.notificationOffer')), 'later')
    } else {
        response = Promise.withResolvers()
        await use(button('Enable notifications'), keys)
        await capture('enrolling', 'Turning notifications on…')
        assert.deepEqual(actions.splice(0), ['enableNotifications'])
        response.resolve(denied)
        await capture('recovery', 'Blocked by this device')
        await button(host === 'android' ? 'Check again' : 'Open notification settings').waitFor()
        await use(button('Close notifications'), keys)
        await dialog.waitFor({ state: 'hidden' })
    }
    await page.goto('https://sample.example.test/')
    await use(button('Settings'), keys)
    await open(on)
    await capture('empty', 'On for this account')
    assert.equal(await button('Open Crew').count(), 0)
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.ok(await button('Notifications').evaluate(node => node === document.activeElement))
    await open({ status: 'unconfigured', problem: null })
    if (host === 'android') {
        await capture('unavailable', 'Default delivery unavailable')
        await button('Choose a UnifiedPush app').waitFor()
        assert.equal(await button('Turn on notifications').count(), 0)
    } else {
        await capture('unavailable', 'Unavailable in this app')
        assert.equal(await dialog.getByRole('button').count(), 1)
    }
    await use(button('Close notifications'), !keys)
    empty = false
    await page.goto('https://sample.example.test/')
    // Navigating before Chats loads would discard the sample crew.
    await page.getByText(bot.name, { exact: true }).first().waitFor()
    await use(button('Settings'), keys)
    await open(off)
    await capture('consent', 'Off for this account')
    await enable(denied)
    await capture('denied', 'Blocked by this device')
    const settings = result => run('Open notification settings', 'enableNotifications', result)
    if (host === 'android') await check({ ...off, permission: 'granted' })
    else {
        await settings(denied)
        await button('Open notification settings').waitFor()
        await settings(on)
        await capture('recovered', 'On for this account')
        await disable({ ...off, permission: 'granted' })
        await button('Turn on notifications').waitFor()
        await enable(new Error('Expo did not issue a notification token.'))
        await capture('exchange', 'Expo didn’t return a usable notification token. Try again.')
    }
    await button('Turn on notifications').waitFor()
    assert.doesNotMatch(await dialog.innerText(), /asked for permission/)
    await enable({ ...on, permission: 'denied' })
    await capture('blocked', 'On, but blocked by this device')
    await button('Turn off notifications').waitFor()
    if (host === 'android') await check(on)
    else await settings(on)
    await disable(new Error('Sample private error'))
    await capture('failed', 'Couldn’t turn notifications off')
    await check(on)
    await disable(off)
    await button('Turn on notifications').waitFor()
    assert.deepEqual(actions.splice(0), host === 'android' ? ['notifications'] : [])
    await enable(on)
    await capture('enabled', 'On for this account')
    await dialog.getByText(host === 'mac' ? /^Click an alert/ : /^Tap an alert/).waitFor()
    await use(button('Open Crew'), keys)
    const trigger = button('Notifications for ' + bot.name)
    await use(trigger, !keys)
    await capture('loading', 'Checking your preference…')
    loaded.resolve()
    const toggle = dialog.getByRole('switch', { name: 'Notify me about ' + bot.name, exact: true })
    await use(toggle, keys)
    await capture('reload', /Couldn’t confirm the change/)
    assert.equal(await toggle.count(), 0)
    if (keys) {
        await page.keyboard.press('Tab')
        assert.ok(await button('Reload setting').evaluate(node => node === document.activeElement))
        await page.keyboard.press('Enter')
    } else await button('Reload setting').click()
    await toggle.waitFor()
    assert.equal(await page.evaluate(() => document.activeElement?.getAttribute('aria-label')), 'Bot notifications for ' + bot.name)
    if (keys) {
        await page.keyboard.press('Tab')
        assert.ok(await toggle.evaluate(node => node === document.activeElement))
        await page.keyboard.press('Space')
    } else await toggle.click()
    await capture('saving', 'Muting…')
    assert.equal(await toggle.isDisabled(), true)
    saved.resolve()
    await capture('muted', 'Muted')
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.ok(await trigger.evaluate(node => node === document.activeElement))
    await use(trigger, keys)
    await dialog.getByText('Muted', { exact: true }).waitFor()
    await use(toggle, !keys)
    await capture('allowed', 'Allowed')
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    await use(button('Close bot notifications'), !keys)
    assert.deepEqual(writes, [{ notifies: false }, { notifies: false }, { notifies: true }])
    assert.deepEqual(actions, [])
    const thread = { id: randomUUID(), botId: bot.id, attention: { hasNew: true }, lastActivityAt: new Date().toISOString() }
    const signal = () => page.evaluate(chat => {
        window.sampleChat = chat
        window.sampleSignal({ kind: 'run.finished', threadId: chat.id })
    }, thread)
    await signal()
    const alert = button(bot.name + ' finished')
    await page.waitForFunction(id => window.refreshedChat === id, thread.id)
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    assert.equal(await alert.count(), 0)
    assert.equal(await button('Dismiss notification').count(), 0)
    assert.deepEqual(actions, [])
    await page.screenshot({ path: join(client, 'dist/native-notification-proof', [host, width, scheme, 'quiet'].join('-') + '.png') })
    assert.deepEqual(errors, [])
}
