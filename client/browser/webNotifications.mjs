// Run after npm run browser. Only the in-memory sample replaces the three Settings actions.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { client, html } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

if (import.meta.main) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath() })
    try {
        await checkWebNotifications(browser, join(client, 'dist/browser'))
        console.log('Browser notification preferences passed.')
    } finally {
        await browser.close()
    }
}

export async function checkWebNotifications(browser, out) {
    const bundle = await readFile(join(out, 'app.js'), 'utf8')
    const entry = "if (action === 'enableNotifications') return client.enableNotifications();"
    assert.ok(bundle.includes(entry), 'Expected the shared notification dispatcher')
    const app = bundle.replace(entry, 'return globalThis.sampleNotifications(action);')
    const policy = await contentSecurityPolicy()
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const page = await browser.newPage({
                viewport: { width, height: 800 }, colorScheme, serviceWorkers: 'block',
            })
            try {
                await check(page, app, policy, width, colorScheme)
            } finally {
                await page.close()
            }
        }
    }
}

async function check(page, app, policy, width, scheme) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    const space = {
        id: randomUUID(), name: 'Sample space ' + 'with a long name '.repeat(6),
        kind: 'team', role: 'owner', slug: 'sample',
    }
    const session = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample', spaces: [space] }
    await page.route('**/*', route => {
        const path = new URL(route.request().url()).pathname
        const reply = json => route.fulfill({ json })
        if (path === '/') return route.fulfill({
            contentType: 'text/html', body: html(), headers: { 'Content-Security-Policy': policy },
        })
        if (path === '/app.js') return route.fulfill({ contentType: 'application/javascript', body: app })
        if (path === '/api/session') return reply(session)
        if (path.endsWith('/appearance')) {
            return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        }
        if (path.endsWith('/signals')) return route.fulfill({ contentType: 'text/event-stream', body: '' })
        if (path.endsWith('/voice/options')) return reply({ listen: {}, speak: {}, live: {}, limits: {} })
        if (path.startsWith('/api/push/')) errors.push('Unexpected push request')
        return reply([])
    })
    await page.addInitScript(() => {
        window.permissionRequests = 0
        Notification.requestPermission = async () => {
            window.permissionRequests++
            return 'denied'
        }
    })
    const actions = []
    let response
    await page.exposeFunction('sampleNotifications', action => {
        actions.push(action)
        return response.promise
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const dialog = page.getByRole('dialog', { name: 'Notifications' })
    const focused = name => button(name).evaluate(node => document.activeElement === node)
    async function press(name) {
        if (width === 360) return button(name).click()
        if (name === 'Settings' || name === 'Notifications') return button(name).press('Enter')
        await button(name).waitFor()
        assert.ok(await focused('Close notifications'), 'Focus stays in the dialog after status changes')
        if (name !== 'Close notifications') await page.keyboard.press('Tab')
        assert.ok(await focused(name), 'Keyboard must reach ' + name)
        await page.keyboard.press('Space')
    }
    async function capture(name, text) {
        await dialog.getByText(text, { exact: true }).waitFor()
        assert.doesNotMatch(await dialog.innerText(), /Sample private|mobile app|device settings/)
        assert.ok(await dialog.evaluate(root => [...root.querySelectorAll('[role=button],[dir=auto]')].every(node => {
            const box = node.getBoundingClientRect()
            return box.left >= 0 && box.right <= innerWidth && node.scrollWidth <= node.clientWidth + 1 &&
                (node.role !== 'button' || box.height >= 44)
        })), 'Content must fit at ' + width + ' in ' + name)
        const file = width + '-' + scheme + '-' + name + '.png'
        await page.screenshot({ path: join(client, 'dist/web-notification-proof', file) })
    }
    async function request(label, expected, result) {
        response = Promise.withResolvers()
        await press(label)
        await dialog.getByText(/^(Checking notifications|Turning notifications (on|off))…$/).waitFor()
        assert.equal(await dialog.getByRole('button').count(), 1)
        assert.deepEqual(actions.splice(0), [expected])
        if (label === 'Notifications') await capture('checking', 'Checking notifications…')
        if (result instanceof Error) response.reject(result)
        else response.resolve(result)
    }

    const off = { status: 'off', permission: 'undetermined', available: true, problem: null }
    const on = { ...off, status: 'on', permission: 'granted' }
    const denied = { ...off, permission: 'denied', problem: 'Sample private refusal' }
    const recheck = result => request('Check again', 'notifications', result)
    const enable = result => request('Turn on notifications', 'enableNotifications', result)
    const disable = result => request('Turn off notifications', 'disableNotifications', result)
    response = Promise.withResolvers()
    response.resolve(off)
    await page.goto('https://sample.example.test/')
    await capture('welcome', 'Stay updated on your bots')
    assert.deepEqual(actions.splice(0), ['notifications'])
    assert.equal(await page.evaluate(() => window.permissionRequests), 0)
    if (width === 360) {
        await button('Maybe later').click()
    } else {
        response = Promise.withResolvers()
        await button('Enable notifications').press('Enter')
        await capture('enrolling', 'Turning notifications on…')
        assert.deepEqual(actions.splice(0), ['enableNotifications'])
        response.resolve(denied)
        await capture('denial', 'Blocked by this browser')
        await button('Close notifications').press('Enter')
    }
    await dialog.waitFor({ state: 'hidden' })
    await press('Settings')
    await page.getByText('Your account in this browser').waitFor()
    assert.deepEqual(actions, [])
    await request('Notifications', 'notifications', off)
    await capture('consent', 'Off in this browser')
    await dialog.getByText(/may ask for permission/).waitFor()
    await enable(denied)
    await capture('denied', 'Blocked by this browser')
    await recheck({ ...off, permission: 'granted' })
    await capture('allowed', 'Off in this browser')
    assert.doesNotMatch(await dialog.innerText(), /ask for permission/)
    await enable({ ...off, problem: 'Sample private error' })
    await capture('enable-error', 'Couldn’t turn notifications on')
    await recheck(off)
    await enable(on)
    await capture('enabled', 'On in this browser')
    await dialog.getByText(/Crew/).waitFor()
    for (const [name, text] of [['Detailed', /Include a short reply/], ['Private', /Show only that/]]) {
        if (width === 360) await button(name).click()
        else await button(name).press('Enter')
        await dialog.getByText(text).waitFor()
        const stored = await page.evaluate(async user => {
            const cache = await caches.open('drover-notification-settings')
            return (await cache.match('/notification-content/' + user)).text()
        }, session.userId)
        assert.equal(stored, name.toLowerCase())
    }
    await button('Close notifications').focus()
    await disable(new Error('Sample private error'))
    await capture('disable-error', 'Couldn’t turn notifications off')
    await recheck({ ...on, permission: 'denied' })
    await capture('blocked', 'On, but blocked by this browser')
    await button('Check again').waitFor()
    await disable({ ...off, permission: 'denied' })
    await capture('disabled', 'Off in this browser')
    await recheck(on)
    await disable({ ...off, permission: 'granted' })
    await button('Turn on notifications').waitFor()
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.ok(await focused('Notifications'))
    await request('Notifications', 'notifications', new Error('Sample private error'))
    await capture('failed', 'Couldn’t check notifications')
    await recheck({ status: 'unconfigured', problem: null })
    await capture('unavailable', 'Unavailable on this server')
    await recheck({ ...off, available: false, permission: 'unavailable' })
    await capture('unsupported', 'Not supported in this browser')
    assert.equal(await dialog.getByRole('button').count(), 1)
    await press('Close notifications')
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await page.evaluate(() => window.permissionRequests), 0)
    assert.deepEqual(actions, [])
    assert.deepEqual(errors, [])
}
