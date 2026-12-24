// Verify the build hash and license text against the same static output the sample host serves.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import client from '../package.json' with { type: 'json' }

export async function checkAboutPreferences(browser, origin, storageState, out) {
    const manifest = JSON.parse(await readFile(join(out, 'manifest.json'), 'utf8'))
    const notices = await readFile(join(out, 'THIRD-PARTY-NOTICES.txt'), 'utf8')
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, viewport: { width, height: 800 },
            })
            try {
                await check(await context.newPage(), origin, width, manifest, notices)
            } finally {
                await context.close()
            }
        }
    }
    const touch = await browser.newContext({ storageState, hasTouch: true, viewport: { width: 360, height: 800 } })
    try {
        const page = await touch.newPage()
        await page.goto(origin)
        await page.getByRole('button', { name: 'Settings', exact: true }).tap()
        await page.getByRole('button', { name: 'Chat on this device' }).tap()
        await page.getByRole('switch', { name: 'Show conversation status bar' }).waitFor()
        assert.equal(await page.getByText('Send shortcut').count(), 0)
    } finally {
        await touch.close()
    }
}

async function check(page, origin, width, manifest, notices) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string', disabled: false })
    const act = name => width === 360 ? button(name).click() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const text = name => page.getByText(name, { exact: true })
    async function fit() {
        assert.ok(await page.evaluate(() => {
            const root = document.querySelector('[role=dialog]') ?? document.body
            return root.scrollWidth <= innerWidth && [...root.querySelectorAll('[role=button],[role=switch]')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })
        }), 'Controls must fit at ' + width)
    }

    const gate = Promise.withResolvers()
    let reads = 0
    // Let the worker install its static shell before simulating a failed notice read.
    let reading = false
    await page.context().route('**/THIRD-PARTY-NOTICES.txt', async route => {
        if (!reading) return route.continue()
        if (++reads === 1) {
            await gate.promise
            return route.fulfill({ status: 503 })
        }
        return route.fulfill({ contentType: 'text/plain', body: notices })
    })
    const bot = { id: randomUUID(), name: 'Sample writer', handle: 'sample-writer', status: 'ready', model: 'sample' }
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, lastActivityAt: new Date().toISOString() }
    const model = 'Sample model ' + 'with a long name '.repeat(8).trim()
    const sent = []
    let modelReads = 0
    await page.route('**/api/spaces/*/**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = json => route.fulfill({ json })
        if (path.endsWith('/bots')) return reply([bot])
        if (path.endsWith('/threads')) return reply([thread])
        if (path.endsWith('/main-thread') || path.endsWith(thread.id)) return reply(thread)
        if (path.endsWith('/messages/page')) return reply({ messages: [], hasEarlier: false })
        if (path.endsWith('/models')) {
            modelReads++
            return reply({ botModel: bot.model, botModelName: model, models: [] })
        }
        if (path.endsWith('/messages')) {
            sent.push(request.postDataJSON().text)
            return route.fulfill({ status: 503, json: {} })
        }
        if (path.endsWith('/seen')) return route.fulfill({ status: 204 })
        return route.fallback()
    })
    const composer = page.getByTestId('chat-composer')
    // Refuse the sample turn so we can also verify that the draft is restored.
    async function send(value, key) {
        await composer.fill(value)
        if (key) await composer.press(key)
        else await act('Send')
        await text('Couldn’t confirm delivery. Check the latest messages before sending again.').waitFor()
        await button('Check latest messages').waitFor()
        assert.deepEqual(sent.splice(0), [value])
        assert.equal(await composer.inputValue(), value)
        await composer.fill('')
    }
    async function chat() {
        await page.goto(origin)
        if (width === 360) await act(/^Sample writer/)
        await text('Start a chat with Sample writer').waitFor()
    }
    async function settings() {
        if (width === 360) await act('Back to chats')
        await act('Settings')
    }
    await chat()
    await text(model).waitFor()
    await fit()
    await act(/^Chat settings, model /)
    await text('This chat').waitFor()
    await alternate('Close')
    await send('Sample keyboard message', 'Enter')
    await settings()
    await act('About')
    await text(client.version).waitFor()
    await text(manifest.files['app.js'].slice(0, 12)).waitFor()
    await fit()
    await page.evaluate(async () => { await navigator.serviceWorker.ready })
    reading = true
    await alternate('Read third-party notices')
    await text('Loading third-party notices…').waitFor()
    gate.resolve()
    await text('Couldn’t read the third-party notices.').waitFor()
    await act('Try again')
    const reader = page.getByText(notices.slice(0, 40))
    await reader.waitFor()
    assert.equal(await reader.textContent(), notices)
    await fit()
    await page.keyboard.press('End')
    await page.waitForFunction(() => [...document.querySelectorAll('[role=dialog] *')].some(node => node.scrollTop > 0))
    await page.keyboard.press('Escape')
    await button('Read third-party notices').waitFor()
    await alternate('Close About')
    await act('Chat on this device')
    const status = page.getByRole('switch', { name: 'Show conversation status bar' })
    assert.equal(await status.getAttribute('aria-checked'), 'true')
    assert.equal(await button('Enter').getAttribute('aria-pressed'), 'true')
    await fit()
    if (width === 360) await status.click()
    else await status.press('Space')
    await alternate('Ctrl or Cmd + Enter')
    await act('Close chat preferences')
    const before = modelReads
    await chat()
    assert.equal(modelReads, before)
    assert.equal(await text(model).count(), 0)
    await act('Chat settings')
    await text('This chat').waitFor()
    await act('Close')
    await composer.fill('Sample first line')
    await composer.press('Enter')
    await composer.press('Shift+Enter')
    assert.equal(await composer.inputValue(), 'Sample first line\n\n')
    await composer.dispatchEvent('keydown', { key: 'Enter', ctrlKey: true, isComposing: true })
    await composer.dispatchEvent('keydown', { key: 'Enter', ctrlKey: true, repeat: true })
    assert.deepEqual(sent, [])
    await send('Sample first line\nSecond line', width === 360 ? 'Meta+Enter' : 'Control+Enter')
    await settings()
    await alternate('Chat on this device')
    assert.equal(await button('Ctrl or Cmd + Enter').getAttribute('aria-pressed'), 'true')
    assert.equal(await status.getAttribute('aria-checked'), 'false')
    await act('Enter, and Ctrl or Cmd + Enter for a new line')
    await text('Shift + Enter also starts a new line.').waitFor()
    await fit()
    await act('Close chat preferences')
    await chat()
    await composer.fill('Sample firstlast')
    for (let step = 0; step < 4; step++) await composer.press('ArrowLeft')
    await composer.press(width === 360 ? 'Meta+Enter' : 'Control+Enter')
    await page.keyboard.type('Second ')
    assert.equal(await composer.inputValue(), 'Sample first\nSecond last')
    assert.deepEqual(sent, [])
    await send('Sample first\nSecond last', 'Enter')
    await settings()
    await act('Chat on this device')
    await status.press('Enter')
    await act('Send button only')
    await alternate('Close chat preferences')
    await chat()
    await text(model).waitFor()
    await composer.fill('Sample button message')
    await composer.press('Control+Enter')
    await composer.press('Meta+Enter')
    await composer.press('Enter')
    assert.deepEqual(sent, [])
    await send('Sample button message')
    assert.deepEqual(errors, [])
}
