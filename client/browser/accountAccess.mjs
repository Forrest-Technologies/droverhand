// Run after npm run browser, or call checkAccountAccess(browser, origin) from the shared proof.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

export async function checkAccountAccess(browser, origin) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({ colorScheme, viewport: { width, height: 800 } })
            try {
                await check(await context.newPage(), origin, width, colorScheme)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, origin, width, scheme) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    if (!origin) {
        origin = 'https://' + 'sample-server-'.repeat(4) + 'app.example.test'
        const policy = await contentSecurityPolicy()
        await page.route('**/*', route => {
            const path = new URL(route.request().url()).pathname
            if (path !== '/' && path !== '/app.js') return route.abort()
            return route.fulfill({
                path: fileURLToPath(new URL('../dist/browser/' + (path === '/' ? 'index.html' : 'app.js'), import.meta.url)),
                headers: { 'Content-Security-Policy': policy },
            })
        })
    }
    const email = 'sample.account@example.test'
    const displayName = 'Sample account'
    const password = randomUUID()
    const newPassword = randomUUID()
    const code = randomUUID()
    const proof = randomUUID()
    const termsVersion = 'Sample version ' + '1'.repeat(48)
    const account = { userId: randomUUID(), email, displayName,
        spaces: [{ id: randomUUID(), kind: 'personal', role: 'owner', name: 'Sample space', slug: 'sample' }] }
    let status = 404
    let registration = 400
    let change = 400
    let reset = 400
    let signIn = 401
    let writes = 0
    let release
    const submit = Promise.withResolvers()
    await page.route('**/api/**', async route => {
        const req = route.request()
        const url = new URL(req.url())
        assert.equal(url.origin, origin)
        const path = url.pathname
        const reply = (status, json) => route.fulfill({ status, json })
        const refuse = status => reply(status, { title: [password, code, newPassword].join(' ') })
        if (path === '/api/push/key') {
            assert.equal(req.method(), 'GET')
            return reply(200, { publicKey: null, problem: 'unconfigured' })
        }
        if (path === '/api/session') return reply(401, {})
        if (path === '/api/setup') return reply(404, {})
        if (path === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + proof + '; Path=/; SameSite=Strict' },
        })
        if (path === '/api/register' && req.method() === 'GET') {
            if (status === 'pending') await new Promise(resolve => { release = resolve })
            return status === 200 ? reply(200, { termsVersion }) : refuse(status)
        }
        if (path === '/api/account/appearance') return reply(200, {
            themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker',
        })
        if (path.startsWith('/api/spaces/')) return reply(200, [])
        assert.equal(req.method(), 'POST')
        assert.ok(req.headers()['x-xsrf-token'] === proof)
        assert.equal(url.search, '')
        if (path === '/api/sign-out') return route.fulfill({ status: 204 })
        writes++
        const payload = req.postDataJSON()
        assert.equal(payload.email ?? email, email)
        if (path === '/api/register') {
            assert.equal(payload.displayName, displayName)
            assert.equal(payload.acceptedTermsVersion, termsVersion)
            assert.ok(payload.password === password)
            if (registration === 400) await submit.promise
            return registration === 201 ? reply(201, account) : refuse(registration)
        }
        if (path === '/api/password-reset') {
            assert.ok(payload.code === code && payload.newPassword === newPassword)
            return reset === 204 ? route.fulfill({ status: 204 }) : refuse(reset)
        }
        if (path === '/api/sign-in') {
            assert.ok(payload.password === newPassword)
            return signIn === 200 ? reply(200, account) : refuse(signIn)
        }
        assert.equal(path, '/api/account/password')
        assert.ok(payload.currentPassword === password && payload.newPassword === newPassword)
        return change === 204 ? route.fulfill({ status: 204 }) : refuse(change)
    })

    const field = label => page.getByLabel(label, { exact: true })
    const button = name => page.getByRole('button', { name, exact: true })
    const act = (name, keyboard = width === 1280) => keyboard
        ? button(name).and(page.locator(':not([aria-disabled=true])')).press('Enter') : button(name).click()
    async function inspect(state, text) {
        if (text) await page.getByText(text).first().waitFor()
        assert.ok(await page.evaluate(() => {
            const root = document.querySelector('[role=dialog]') ?? document.body
            return root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button],input,[role=switch]')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })
        }), state + ' controls should fit at ' + width)
        const visible = await page.locator('body').innerText()
        const stored = await page.evaluate(() => JSON.stringify([sessionStorage, localStorage, history.state, location.href]))
        for (const secret of [password, newPassword, code]) assert.ok(!(visible + stored).includes(secret))
        if (process.env.DROVER_ACCOUNT_SCREENSHOTS) {
            await page.screenshot({ path: process.env.DROVER_ACCOUNT_SCREENSHOTS + '/' + [width, scheme, state].join('-') + '.png' })
        }
    }
    await page.goto(origin, { waitUntil: 'networkidle' })
    await inspect('closed', 'Use a reset code')
    assert.equal(await button('Create an account').count(), 0)
    status = 200
    await page.reload()
    await inspect('open', 'Create an account')
    await field('Email address').fill(email)
    await field('Password').fill(password)
    status = 'pending'
    await act('Create an account')
    await inspect('checking', 'Checking this server…')
    status = 404
    release()
    await inspect('policy-changed', /not taking new accounts/)
    status = 200
    await act('Back to sign in')
    assert.equal(await field('Password').inputValue(), '')
    await act('Create an account', width === 360)
    await field('Display name').fill(displayName)
    await field('Password').fill(password)
    assert.equal(await button('Create account').isDisabled(), true)
    const accept = page.getByRole('switch', { name: 'I accept the terms of service, version ' + termsVersion })
    await inspect('terms')
    if (width === 360) await accept.click()
    else await accept.press('Space')
    await act('Create account')
    await inspect('sending', 'Creating account…')
    assert.equal(await field('Password').inputValue(), '')
    assert.ok(await button('Back to sign in').isDisabled())
    submit.resolve()
    await inspect('refused', /Check your name/)
    assert.equal(await field('Password').inputValue(), '')
    assert.equal(await field('Email address').inputValue(), email)
    assert.equal(await field('Display name').inputValue(), displayName)
    registration = 501
    await field('Password').fill(password)
    await act('Create account')
    await inspect('verification', /verified email/)
    registration = 201
    await field('Password').fill(password)
    await act('Create account')
    await act('Settings')
    await inspect('settings', 'Change password')
    await act('Change password')
    await field('Current password').fill(password)
    await field('New password').fill(newPassword)
    await page.keyboard.press('Escape')
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    await act('Change password')
    assert.equal(await field('Current password').inputValue(), '')
    assert.equal(await field('New password').inputValue(), '')
    const changeFields = async () => {
        await field('Current password').fill(password)
        await field('New password').fill(newPassword)
    }
    await changeFields()
    await inspect('change')
    await field('New password').press('Enter')
    await inspect('wrong-current', /Check your current password/)
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Current password')
    assert.ok(await field('New password').inputValue() === newPassword)
    change = 204
    await page.getByRole('dialog').getByRole('button', { name: 'Change password' }).click()
    await inspect('changed', 'Password changed. Your other devices were signed out.')
    change = 401
    await act('Change password')
    await changeFields()
    await field('New password').press('Enter')
    await inspect('ended', /Your session ended/)
    await act('Use a reset code')
    await field('Email address').fill(email)
    await field('Reset code').fill(code)
    await field('New password').fill(newPassword)
    await act('Back to sign in', width === 360)
    await act('Use a reset code')
    assert.equal(await field('Reset code').inputValue(), '')
    assert.equal(await field('New password').inputValue(), '')
    await inspect('reset')
    assert.equal(await field('Reset code').getAttribute('type'), 'password')
    assert.equal(await field('New password').getAttribute('type'), 'password')
    assert.ok(await button('Set password').isDisabled())
    const resetFields = async () => {
        await field('Email address').fill(email)
        await field('Reset code').fill(' ' + code + ' ')
        await field('New password').fill(newPassword)
    }
    await resetFields()
    await act('Set password')
    await inspect('expired', /If the code expired/)
    reset = 204
    await act('Set password', width === 360)
    await inspect('fallback', /Sign in with your new password/)
    assert.equal(await field('Password').inputValue(), '')
    assert.equal(await field('Email address').inputValue(), email)
    signIn = 200
    await act('Use a reset code')
    await resetFields()
    await field('New password').press('Enter')
    await inspect('signed-in', 'Password changed.')
    await button('Settings').waitFor()
    assert.equal(writes, 11)
    assert.deepEqual(errors, [])
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath() })
    try {
        await checkAccountAccess(browser)
        console.log('Account access passed at 360 and 1280 in dark and light.')
    } finally {
        await browser.close()
    }
}
