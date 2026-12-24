// Run after npm run browser. Only this in-memory copy simulates Android and its scoped push actions.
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
        await checkUnifiedPushPreferences(browser, join(client, 'dist/browser'))
    } finally {
        await browser.close()
    }
}

export async function checkUnifiedPushPreferences(browser, out) {
    const bundle = await readFile(join(out, 'app.js'), 'utf8')
    const platform = '.notificationHost)("web", false)'
    const transport = 'return transport(action, args, onEvent);'
    assert.ok(bundle.includes(platform) && bundle.includes(transport))
    const app = bundle.replace(platform, '.notificationHost)("android", false)').replace(transport, `
    if (['notifications', 'enableNotifications', 'disableNotifications', 'unifiedPushOptions', 'enableUnifiedPush'].includes(action)) {
        return globalThis.samplePush(action, args);
    }
    ${transport}`)
    const policy = await contentSecurityPolicy()
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const page = await browser.newPage({ viewport: { width, height: 800 }, colorScheme, serviceWorkers: 'block' })
            try {
                await check(page, width, colorScheme, app, policy)
                console.log('Android delivery preferences', width, colorScheme, 'passed')
            } finally {
                await page.close()
            }
        }
    }
}

async function check(page, width, scheme, app, policy) {
    page.setDefaultTimeout(5000)
    const space = { id: randomUUID(), name: 'Sample field team', kind: 'team', role: 'member', slug: 'sample' }
    const session = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample', spaces: [space] }
    const errors = [], calls = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => {
        const path = new URL(route.request().url()).pathname
        const reply = json => route.fulfill({ json })
        if (path === '/') return route.fulfill({
            contentType: 'text/html', body: html(), headers: { 'Content-Security-Policy': policy },
        })
        if (path === '/app.js') return route.fulfill({ contentType: 'application/javascript', body: app })
        if (path === '/api/session') return reply(session)
        if (path.endsWith('/appearance')) return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        if (path.endsWith('/signals')) return route.fulfill({ contentType: 'text/event-stream', body: '' })
        if (path.endsWith('/voice/options')) return reply({ listen: {}, speak: {}, live: {}, limits: {} })
        if (path.startsWith('/api/push/')) errors.push(path)
        return reply([])
    })

    const off = { status: 'off', permission: 'undetermined', available: true, problem: null }
    const on = { ...off, status: 'on', permission: 'granted' }
    const unconfigured = { status: 'unconfigured', problem: 'Sample private build error' }
    const first = { id: 'test.sample.delivery', name: 'Sample alerts' }
    const second = { id: 'test.sample.' + 'longpackage'.repeat(8), name: 'Sample field office' + ' regional delivery'.repeat(6) }
    const installed = { distributors: [second, first] }
    const empty = { distributors: [] }
    let state = off, options = empty
    await page.exposeFunction('samplePush', (action, args) => {
        calls.push({ action, args })
        if (action === 'disableNotifications' && state === unconfigured) return { ...off, permission: 'granted' }
        const result = action === 'unifiedPushOptions' ? options : state
        if (result instanceof Error) throw result
        return result
    })

    const button = name => page.getByRole('button', { name, exact: true })
    const dialog = page.getByRole('dialog')
    const keyboard = scheme === 'dark'
    const choose = 'Choose a UnifiedPush app'
    const enable = 'Turn on with UnifiedPush'
    const remove = 'Turn off notifications'
    const check = 'Check again'
    const label = app => 'Select ' + app.name + ' (' + app.id + ')'
    const scope = { account: session.email, space: space.id }
    const status = { action: 'notifications', args: scope }
    const discover = { action: 'unifiedPushOptions', args: scope }
    const disable = { action: 'disableNotifications', args: scope }
    const enroll = app => ({ action: 'enableUnifiedPush', args: { ...scope, distributor: app.id } })
    const expectCalls = (...expected) => assert.deepEqual(calls.splice(0), expected)

    async function press(name) {
        const target = button(name)
        if (!keyboard) return target.click()
        if (name === 'Settings' || name === 'Notifications') return target.press('Enter')
        await target.waitFor()
        const count = await dialog.getByRole('button').count()
        for (let i = 0; i <= count; i++) {
            if (await target.evaluate(node => node === document.activeElement)) return page.keyboard.press('Space')
            await page.keyboard.press('Tab')
        }
        assert.fail('Unreachable by Tab: ' + name)
    }
    async function capture(name, words) {
        await dialog.getByText(words, { exact: true }).waitFor()
        assert.doesNotMatch(await dialog.innerText(), /Sample private|browser/)
        assert.ok(await dialog.evaluate(root => [...root.querySelectorAll('[role=button],[dir=auto]')].every(node => {
            const box = node.getBoundingClientRect()
            const clipped = getComputedStyle(node).textOverflow === 'ellipsis'
            return box.left >= 0 && box.right <= innerWidth && (clipped || node.scrollWidth <= node.clientWidth + 1) &&
                (!node.matches('[role=button]') || box.height >= 44)
        })), 'Content must fit in ' + name)
        if (import.meta.main) await page.screenshot({ path: join(client, 'dist/unified-push-proof', [width, scheme, name].join('-') + '.png') })
    }

    await page.goto('https://sample.example.test/')
    await press('Maybe later')
    await dialog.waitFor({ state: 'hidden' })
    expectCalls(status)
    await press('Settings')
    await press('Notifications')
    await capture('default', 'Off for this account')
    expectCalls(status)
    state = on
    await press('Turn on notifications')
    await capture('expo', 'Delivery through Expo')
    expectCalls({ action: 'enableNotifications', args: scope }, discover)
    assert.equal(await button(choose).count(), 0)
    state = off
    await press(remove)
    await button(choose).waitFor()
    expectCalls(disable, status)

    const loading = Promise.withResolvers()
    options = loading.promise
    await press(choose)
    await capture('loading', 'Checking notifications…')
    assert.equal(await dialog.getByRole('button').count(), 1)
    loading.resolve(empty)
    await capture('empty', 'No UnifiedPush apps installed')
    expectCalls(status, discover)
    options = { ...empty, problem: 'Sample private error' }
    await press(check)
    await capture('unavailable', 'UnifiedPush unavailable')
    expectCalls(status, discover)
    options = installed
    await press(check)
    await capture('choices', choose)
    expectCalls(status, discover)
    assert.ok(await button(enable).isDisabled())
    await press(label(second))
    await capture('selected', 'Selected')
    assert.equal(await button(label(second)).getAttribute('aria-pressed'), 'true')
    expectCalls()
    await press('Back to notification settings')
    await button(choose).waitFor()
    expectCalls(status)

    state = unconfigured
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    await press('Notifications')
    await capture('no-expo', 'Default delivery unavailable')
    assert.equal(await button('Turn on notifications').count(), 0)
    await press(choose)
    await button(enable).waitFor()
    assert.ok(await button(enable).isDisabled())
    await press(label(first))
    expectCalls(status, status, discover)
    state = { ...off, permission: 'denied', problem: 'Sample private denial' }
    await press(enable)
    await capture('denied', 'Blocked by this device')
    assert.equal(await dialog.getByRole('button').count(), 2)
    expectCalls(enroll(first))

    state = unconfigured
    await press(check)
    await press(choose)
    await press(label(second))
    expectCalls(status, status, discover)
    state = on
    options = { ...installed, selected: second.id }
    await press(enable)
    await capture('active', /UnifiedPush via Sample field/)
    expectCalls(enroll(second), discover)
    assert.equal(await button(choose).count(), 0)
    state = new Error('Sample private removal error')
    await press(remove)
    await capture('failure', 'Couldn’t turn notifications off')
    expectCalls(disable)
    state = { ...on, problem: 'Sample private missing app' }
    options = { ...empty, selected: second.id, problem: state.problem }
    await press(check)
    await capture('missing', 'UnifiedPush app missing')
    expectCalls(status, discover)
    state = unconfigured
    await press(remove)
    await capture('removed', 'Default delivery unavailable')
    assert.equal(await button('Turn on notifications').count(), 0)
    expectCalls(disable, status)
    options = new Error('The session changed. Try again.')
    await press(choose)
    await capture('session', 'Your session changed')
    assert.equal(await dialog.getByRole('button').count(), 1)
    expectCalls(status, discover)
    assert.deepEqual(errors, [])
}
