// Run after npm run browser. Exercise the device entry in memory with an offline Request.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { html } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const bundle = await readFile(new URL('../dist/browser/app.js', import.meta.url), 'utf8')
const step = "var initialStep = 'browser';"
const transport = 'function configureTransport(request) {'
assert.ok(bundle.includes(step) && bundle.includes(transport))
const sample = bundle.replace(step, "var initialStep = 'connect';")
    .replace(transport, transport + ' request = globalThis.sampleRequest;')
const policy = await contentSecurityPolicy()
const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280]) for (const colorScheme of ['dark', 'light']) {
        const page = await browser.newPage({
            viewport: { width, height: 800 }, hasTouch: width === 360, colorScheme, reducedMotion: 'reduce',
        })
        try {
            await exercise(page, width, colorScheme)
        } finally {
            await page.close()
        }
    }
    console.log('Device server choice passed at 360 and 1280 in dark and light.')
} finally {
    await browser.close()
}

async function exercise(page, width, mode) {
    page.setDefaultTimeout(5000)
    const host = 'sample' + 'a'.repeat(54) + '.example.test'
    const origin = 'https://' + host
    const other = 'https://other.example.test'
    const project = { id: randomUUID(), name: 'Sample route notes', instructions: '' }
    const link = 'https://sample.example.test/projects/' + project.id
    const email = 'sample@example.test'
    const password = randomUUID()
    const problem = 'No server was found at ' + host + '. Check the spelling and your network.'
    const errors = []
    const actions = []
    const probe = Promise.withResolvers()
    const registration = Promise.withResolvers()
    const person = { account: email, displayName: 'Sample owner', spaces: [{ id: randomUUID(), name: 'Sample space', role: 'owner' }] }
    let device = false
    let server
    let restored = false
    let failSetup = false
    let first = true
    let setup = false
    page.on('pageerror', error => errors.push(error.message))
    await page.addInitScript(() => { window.open = url => { window.guide = url } })
    await page.route('**/*', route => {
        const url = route.request().url()
        if (url === link) return route.fulfill({
            contentType: 'text/html', body: html(), headers: { 'Content-Security-Policy': policy },
        })
        if (url === new URL('/app.js', link).href) return route.fulfill({
            contentType: 'application/javascript', body: device ? sample : bundle,
        })
        if (!device && new URL(url).origin === new URL(link).origin) {
            if (url.endsWith('/api/session')) return route.fulfill({ status: 401, json: {} })
            if (url.endsWith('/api/setup')) return route.fulfill({ status: 404, json: {} })
            if (url.endsWith('/api/register')) return route.fulfill({ json: { termsVersion: null } })
        }
        if (new URL(url).pathname.startsWith('/api/')) errors.push('Unexpected HTTP request')
        return route.abort()
    })
    await page.exposeFunction('sampleRequest', async (action, args) => {
        actions.push(action)
        if (action === 'themes') return []
        if (action === 'address') return server ?? null
        if (action === 'resume') return restored ? person : null
        if (action === 'checkServer') {
            assert.deepEqual(Object.keys(args), ['address'])
            if (first) {
                first = false
                await probe.promise
                throw new Error(problem)
            }
            if (args.address.startsWith('http://')) throw new Error(
                host + ' did not answer over HTTPS. This app connects to another machine only over HTTPS, ' +
                'so your password is not readable on the network. Put the server behind HTTPS and use that address.',
            )
            server = args.address === other ? other : origin
            return { address: server }
        }
        if (['setupStatus', 'registrationStatus', 'register'].includes(action) && args.server !== server) {
            errors.push('Wrong server for ' + action)
        }
        if (action === 'setupStatus' && failSetup) throw new Error('Sample unavailable')
        if (action === 'setupStatus') return { open: setup, requiresCode: setup }
        if (action === 'registrationStatus') return { termsVersion: null }
        if (action === 'register') {
            assert.ok(args.password === password && args.email === email)
            await registration.promise
            throw new Error('Sample refusal')
        }
        if (action === 'login') {
            assert.ok(args.address === other && args.password === password && args.email === email)
            return person
        }
        if (action === 'projects') return [project]
        if (action === 'getProject') return project
        if (action === 'appearance' || action === 'deviceTheme') return null
        return []
    })
    const field = label => page.getByLabel(label, { exact: true })
    const address = field('Server address')
    const button = name => page.getByRole('button', { name, exact: true })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const selected = () => page.waitForFunction(() => {
        const input = document.activeElement
        return input?.getAttribute('aria-label') === 'Server address' &&
            input.selectionStart === 0 && input.selectionEnd === input.value.length
    })
    async function inspect(state) {
        assert.equal(page.url(), link)
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button],input,[dir=auto]')].every(node => {
                const box = node.getBoundingClientRect()
                const control = node.matches('input,[role=button]')
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 &&
                    (control ? box.height >= 44 : node.scrollWidth <= node.clientWidth + 1))
            })), state + ' at ' + width)
        if (process.env.DROVER_SERVER_SHOTS) await page.screenshot({
            path: process.env.DROVER_SERVER_SHOTS + '/' + [width, mode, state].join('-') + '.png',
        })
    }
    await page.goto(link)
    await button('Create an account').waitFor()
    assert.equal(await address.count(), 0)
    assert.equal(await button('Use another server').count(), 0)
    await act('Create an account')
    await field('Display name').waitFor()
    assert.equal(await button('Use another server').count(), 0)
    assert.equal(page.url(), link)
    device = true
    await page.reload()
    await selected()
    await inspect('empty')
    await act('Connect')
    await page.getByRole('alert').getByText(/Enter the address/).waitFor()
    await selected()
    await inspect('required')
    await address.fill(host)
    await address.press('Enter')
    await button('Connecting…').waitFor()
    assert.ok(await button('Connecting…').isDisabled())
    assert.ok(!await address.isEditable())
    assert.equal(await page.locator('input').count(), 1)
    await inspect('checking')
    assert.deepEqual(actions, ['themes', 'address', 'checkServer'])
    probe.resolve()
    await page.getByText(problem, { exact: true }).waitFor()
    await selected()
    await inspect('failure')
    const guide = 'How to serve DroverHand over HTTPS'
    assert.equal(await button(guide).count(), 0)
    await address.fill('http://' + host)
    await act('Connect')
    await button(guide).waitFor()
    await inspect('https')
    await act(guide)
    assert.match(await page.evaluate(() => window.guide), /self-hosting.md#reaching-droverhand-from-other-devices$/)
    await address.fill(host + '/sign-in?sample=' + randomUUID())
    await act('Connect')
    await button('Create an account').waitFor()
    await page.getByText(origin, { exact: true }).waitFor()
    await inspect('sign-in')
    assert.equal(await page.getByText(/\?sample=/).count(), 0)
    await field('Email address').fill(email)
    await field('Password').fill(password)
    await act('Create an account')
    await field('Display name').fill('Sample owner')
    assert.equal(await field('Password').inputValue(), '')
    await page.getByText(origin, { exact: true }).waitFor()
    await inspect('registration')
    await field('Password').fill(password)
    await act('Create account')
    await button('Creating account…').waitFor()
    assert.ok(await button('Use another server').isDisabled())
    registration.resolve()
    await page.getByRole('alert').waitFor()
    await inspect('refused')
    await act('Use another server')
    await selected()
    assert.equal(await address.inputValue(), origin)
    await inspect('change')
    failSetup = true
    await address.fill(other)
    await act('Connect')
    await button('Check server setup').waitFor()
    await inspect('retry-setup')
    failSetup = false
    setup = true
    await act('Check server setup')
    await field('Setup code').waitFor()
    await inspect('setup')
    await act('Use another server')
    await selected()
    setup = false
    await act('Connect')
    await act('Use a reset code')
    await field('Reset code').fill(randomUUID())
    await act('Use another server')
    await selected()
    await act('Connect')
    assert.equal(await field('Email address').inputValue(), '')
    assert.equal(await field('Password').inputValue(), '')
    await field('Email address').fill(email)
    await field('Password').fill(password)
    await act('Use another server')
    await selected()
    await act('Connect')
    assert.equal(await field('Email address').inputValue(), '')
    assert.equal(await field('Password').inputValue(), '')
    await field('Email address').fill(email)
    await field('Password').fill(password)
    await act('Sign in')
    await page.getByText(project.name, { exact: true }).first().waitFor()
    assert.equal(page.url(), link)
    assert.ok(actions.includes('getProject'))
    await page.reload()
    await selected()
    assert.equal(await address.inputValue(), other)
    assert.equal(await field('Password').count(), 0)
    restored = true
    const checks = actions.filter(action => action === 'checkServer').length
    await page.reload()
    await page.getByText(project.name, { exact: true }).first().waitFor()
    assert.equal(actions.filter(action => action === 'checkServer').length, checks)
    assert.deepEqual(errors, [])
}
