import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { resolve } from 'node:path'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const origin = 'https://sample.test'
async function sample(page, out) {
    const bot = { id: randomUUID(), name: 'Sample writer', handle: 'sample-writer', status: 'ready', model: 'sample' }
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, lastActivityAt: new Date().toISOString() }
    const space = { id: randomUUID(), kind: 'team', name: 'Sample workspace', slug: 'sample', role: 'owner' }
    const session = {
        userId: randomUUID(), displayName: 'Sample reader', email: 'sample@example.test',
        spaces: [space], sessionOnly: false,
    }
    const headers = { 'Content-Security-Policy': await contentSecurityPolicy() }
    await page.context().addCookies([{ name: 'XSRF-TOKEN', value: randomUUID(), url: origin }])
    await page.route('**/*', route => {
        const url = new URL(route.request().url())
        if (url.origin !== origin) return route.abort()
        const path = url.pathname
        const reply = json => route.fulfill({ json })
        if (path === '/') return route.fulfill({ path: resolve(out, 'index.html'), headers })
        if (['/app.js', '/manifest.json'].includes(path)) return route.fulfill({ path: resolve(out, path.slice(1)) })
        if (path === '/api/session') return reply(session)
        if (path === '/api/account/appearance') return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        if (path.endsWith('/bots')) return reply([bot])
        if (path.endsWith('/threads')) return reply([thread])
        if (path.endsWith('/main-thread') || path.endsWith(thread.id)) return reply(thread)
        if (path.endsWith('/messages/page')) return reply({ messages: [], hasEarlier: false })
        if (path.endsWith('/models')) return reply({ botModel: bot.model, botModelName: 'Sample model', models: [] })
        if (path.endsWith('/seen') || path.endsWith('/antiforgery')) return route.fulfill({ status: 204 })
        if (path.endsWith('/skill-proposals')) return reply({ proposals: [] })
        return reply([])
    })
}

// The standalone proof uses the same static bundle as the shared browser runner.
// Run npm run browser, then node browser/webInstall.mjs from client/.
function simulateBrowser(memoryOnly) {
    // A reload would lose the draft entirely on a device that blocks session storage.
    if (memoryOnly) Object.defineProperty(window, 'sessionStorage', { value: undefined })
    const worker = new EventTarget()
    const registration = new EventTarget()
    const sample = window.sampleInstall = {
        prompts: 0, messages: [], scopes: [], failCheck: true, failApply: true,
        offer(outcome) {
            const event = new Event('beforeinstallprompt', { cancelable: true })
            event.prompt = async () => {
                sample.prompts++
                if (outcome === 'error') throw new Error()
                return { outcome }
            }
            window.dispatchEvent(event)
            return event.defaultPrevented
        },
        finish() {
            registration.waiting = null
            registration.active = worker
            worker.state = 'activated'
            worker.dispatchEvent(new Event('statechange'))
            navigator.serviceWorker.dispatchEvent(new Event('controllerchange'))
        },
    }
    worker.postMessage = message => {
        sample.messages.push(message)
        if (sample.failApply) {
            sample.failApply = false
            throw new Error()
        }
    }
    registration.active = new EventTarget()
    registration.update = async () => {
        if (sample.failCheck) {
            sample.failCheck = false
            throw new Error()
        }
        registration.installing = worker
        worker.state = 'installing'
        registration.dispatchEvent(new Event('updatefound'))
        registration.installing = null
        registration.waiting = worker
        worker.state = 'installed'
        worker.dispatchEvent(new Event('statechange'))
    }
    navigator.serviceWorker.getRegistration = async scope => {
        sample.scopes.push(scope)
        return registration
    }
}

export async function checkWebInstall(browser, out) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const page = await browser.newPage({ colorScheme, viewport: { width, height: 800 } })
            try {
                await sample(page, out)
                await page.addInitScript(simulateBrowser, colorScheme === 'light')
                await exercise(page, width, colorScheme)
            } finally {
                await page.close()
            }
        }
    }
}

async function exercise(page, width, colorScheme) {
    const errors = []
    page.on('pageerror', error => errors.push(error))
    page.setDefaultTimeout(6000)
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => width === 360 ? button(name).click() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const status = text => page.locator('[aria-live=polite]').getByText(text).waitFor()
    const offer = async outcome => assert.ok(await page.evaluate(choice => window.sampleInstall.offer(choice), outcome))
    async function fit(stage) {
        assert.ok(await page.getByRole('dialog').evaluate(root =>
            root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button]')].every(button => {
                const box = button.getBoundingClientRect()
                return box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44
            })), stage)
        if (process.env.DROVER_INSTALL_SHOTS) await page.screenshot({
            path: resolve(process.env.DROVER_INSTALL_SHOTS, width + '-' + colorScheme + '-' + stage + '.png'),
            animations: 'disabled',
        })
    }
    const composer = page.getByTestId('chat-composer')
    const draft = 'Sample draft pending review. '.repeat(20).trim()
    async function resumeDraft() {
        await act('Close About')
        await act('Chats')
        if (width === 360) await act(/^Sample writer/)
        await page.waitForFunction(value => document.querySelector('[data-testid=chat-composer]')?.value === value, draft)
    }
    await page.goto(origin)
    if (width === 360) await act(/^Sample writer/)
    await page.getByText('Start a chat with Sample writer').waitFor()
    await composer.fill(draft)
    await offer('dismissed')
    if (width === 360) await act('Back to chats')
    await act('Settings')
    await act('About')
    await button('Check for updates').waitFor()
    assert.equal(await page.evaluate(() => window.sampleInstall.prompts), 0)
    await fit('offer')
    await button('Close About').focus()
    await page.keyboard.press('Tab')
    assert.ok(await button('Install DroverHand').evaluate(node => document.activeElement === node))
    await page.keyboard.press('Enter')
    await status(/Installation canceled/)
    await page.keyboard.press('Tab')
    assert.ok(await button('Check for updates').evaluate(node => document.activeElement === node))
    assert.equal(await button('Install DroverHand').count(), 0)
    await fit('manual')
    await offer('error')
    await alternate('Install DroverHand')
    await status(/Couldn’t open/)
    await offer('accepted')
    await act('Install DroverHand')
    await status(/Installation requested/)
    await page.evaluate(() => window.dispatchEvent(new Event('appinstalled')))
    await status(/is installed/)
    await alternate('Check for updates')
    await status(/Couldn’t check/)
    await fit('failure')
    await act('Check for updates')
    await status(/An update is ready/)
    await fit('ready')
    await page.keyboard.press('Escape')
    await alternate('About')
    await button('Apply update').waitFor()
    assert.deepEqual(await page.evaluate(() => window.sampleInstall.messages), [])
    await button('Close About').focus()
    await page.keyboard.press('Tab')
    assert.ok(await button('Apply update').evaluate(node => document.activeElement === node))
    await act('Apply update')
    await status(/Couldn’t confirm/)
    await alternate('Apply update')
    await status(/Applying the update/)
    await fit('applying')
    if (colorScheme === 'light') {
        await resumeDraft()
        await composer.focus()
        await page.evaluate(() => window.sampleInstall.finish())
        assert.equal(await composer.inputValue(), draft)
        if (width === 360) await act('Back to chats')
        await act('Settings')
        await act('About')
    } else {
        await page.evaluate(() => window.sampleInstall.finish())
    }
    await status(/Update applied/)
    await fit('applied')
    assert.equal(await button('Apply update').count(), 0)
    await resumeDraft()
    const { scopes, prompts, messages } = await page.evaluate(() => window.sampleInstall)
    assert.ok(scopes.length && scopes.every(scope => scope === '/'))
    assert.equal(prompts, 3)
    assert.deepEqual(messages, [{ type: 'SKIP_WAITING' }, { type: 'SKIP_WAITING' }])
    assert.deepEqual(errors, [])
}

if (import.meta.main) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath() })
    try {
        await checkWebInstall(browser, resolve(import.meta.dirname, '../dist/browser'))
        console.log('Browser installation and update proof passed.')
    } finally {
        await browser.close()
    }
}
