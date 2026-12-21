// Run after npm run browser. Inject only the device port in memory, never in a shipped bundle.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { html } from './build.mjs'

const { chromium } = await loadPlaywright()
const bundle = await readFile('dist/browser/app.js', 'utf8')
const entry = 'function createDroverClient(options) {'
assert.ok(bundle.includes(entry))
const app = bundle.replace(entry, entry + ' options.sharing = globalThis.sampleSharing;')
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['light', 'dark']) await check(width, colorScheme)
    }
} finally {
    await browser.close()
}

async function check(width, colorScheme) {
    const page = await browser.newPage({ viewport: { width, height: 780 }, colorScheme })
    page.setDefaultTimeout(4000)
    const space = { id: randomUUID(), name: 'Sample space', kind: 'team', role: 'owner', slug: 'sample' }
    const bot = { id: randomUUID(), name: 'Sample editor', handle: 'sample-editor', status: 'ready', model: 'sample' }
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, lastActivityAt: new Date().toISOString() }
    const file = { id: randomUUID(), name: 'Sample notes.txt', size: 3, kind: 'text', contentType: 'text/plain' }
    const session = { email: 'sample@example.test', displayName: 'Sample', spaces: [space], userId: randomUUID() }
    const errors = []
    let sends = 0, uploads = 0, downloads = 0
    let crew = [bot]
    let fail = false
    let waitForCrew, waitForDownload
    await page.addInitScript(() => {
        window.shared = []
        window.sampleSharing = {
            listen(wake) {
                window.offer = (text, name) => {
                    window.pending = { text, files: name ? [{
                        localId: 'sample', name, size: 3, contentType: 'text/plain',
                        async *read() { yield new Uint8Array([97, 98, 99]) },
                        release() {},
                    }] : [] }
                    wake()
                }
                return () => {}
            },
            async take() {
                const payload = window.pending
                window.pending = null
                return payload
            },
            reset() {},
            async send(file) { window.shared.push([...file.bytes]) },
        }
    })
    page.on('pageerror', e => errors.push(e.message))
    await page.route('**/*', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = (json, status = 200) => route.fulfill({ status, json })
        if (path === '/') return route.fulfill({ contentType: 'text/html', body: html(),
            headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/' } })
        if (path === '/app.js') return route.fulfill({ contentType: 'application/javascript', body: app })
        if (path === '/api/session') return reply(session)
        if (path.endsWith('/appearance')) return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme' })
        if (path.endsWith('/bots')) {
            await waitForCrew?.promise
            return fail ? reply({}, 503) : reply(crew)
        }
        if (path.endsWith('/threads')) return reply([thread])
        if (path.endsWith('/main-thread') || path.endsWith(thread.id)) return reply(thread)
        if (path.endsWith('/messages/page')) return reply({ messages: [], hasEarlier: false })
        if (path.endsWith('/messages')) sends++
        if (path.endsWith('/attachment-rules') || path.endsWith('/files/rules'))
            return reply({ maxFileBytes: 1024, maxFilesPerMessage: 3, modelReadsImages: false, hasSandbox: true })
        if (path.endsWith('/files') && request.method() === 'POST') {
            uploads++
            assert.equal(request.postData(), 'abc')
            return reply(file, 201)
        }
        if (path.endsWith('/native-preview')) return reply({ markdown: 'Sample preview' })
        if (path.endsWith(file.id)) {
            downloads++
            await waitForDownload?.promise
            if (fail) return reply({}, 503)
            return route.fulfill({ contentType: 'text/plain', body: 'abc' })
        }
        if (path.endsWith('/signals')) return route.fulfill({ contentType: 'text/event-stream', body: '' })
        if (path.endsWith('/voice/options')) return reply({ listen: {}, speak: {}, live: {}, limits: {} })
        return reply([])
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const press = locator => width === 360 ? locator.click() : locator.press('Enter')
    const capture = async state => {
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
        await page.screenshot({ path: `dist/share-${width}-${colorScheme}-${state}.png` })
    }
    try {
        await page.goto('https://sample.test/')
        if (width === 360) await press(button('Sample editor, sample-editor'))
        const input = page.getByLabel('Message Sample editor')
        await input.fill('Sample existing draft')
        const offer = () => page.evaluate(() => window.offer('Sample shared text', 'Sample notes.txt'))
        crew = []
        waitForCrew = Promise.withResolvers()
        await offer()
        await page.getByText('Loading your crew…').waitFor()
        await capture('loading')
        waitForCrew.resolve()
        await page.getByText(/Create or resume/).waitFor()
        await capture('empty')
        await press(button('Close review share'))
        fail = true
        await offer()
        await button('Try again').waitFor()
        await capture('failure')
        fail = false
        crew = [bot]
        await press(button('Try again'))
        await button('Add to draft').waitFor()
        assert.equal(await button('Add to draft').isDisabled(), true)
        await page.keyboard.press('Escape')
        await button('Add to draft').waitFor({ state: 'hidden' })
        assert.equal(await input.inputValue(), 'Sample existing draft')
        await page.evaluate(() => window.offer('Sample long text. '.repeat(40), 'Sample ' + 'notes'.repeat(24) + '.txt'))
        await button('Read full text').waitFor()
        await capture('long')
        await press(button('Read full text'))
        await press(button('Close review share'))
        crew = [bot, ...Array.from({ length: 5 }, (_, index) => ({
            ...bot, id: randomUUID(), name: 'Sample writer ' + index, handle: 'sample-writer-' + index,
        }))]
        await offer()
        await page.getByLabel('Find a bot').fill('editor')
        const recipient = page.getByRole('dialog').getByRole('button', { name: /Sample editor/ })
        await press(recipient)
        await capture('selected')
        assert.equal(uploads, 0)
        await press(button('Add to draft'))
        await button('Preview Sample notes.txt').waitFor()
        assert.equal(await input.inputValue(), 'Sample existing draft\nSample shared text')
        await capture('draft')
        assert.equal(uploads, 1)
        assert.equal(sends, 0)
        await press(button('Preview Sample notes.txt'))
        await page.getByText('Sample preview').waitFor()
        await capture('preview')
        assert.equal(downloads, 0)
        waitForDownload = Promise.withResolvers()
        await press(button('Share file'))
        await page.getByText('Preparing file…').waitFor()
        await capture('preparing')
        await press(button('Cancel share'))
        waitForDownload.resolve()
        await button('Share file').waitFor()
        assert.deepEqual(await page.evaluate(() => window.shared), [])
        fail = true
        await press(button('Share file'))
        await page.getByText(/Couldn’t share this file/).waitFor()
        await capture('share-error')
        fail = false
        await press(button('Share file'))
        await page.waitForFunction(() => window.shared.length)
        assert.deepEqual(await page.evaluate(() => window.shared), [[97, 98, 99]])
        assert.equal(downloads, 3)
        assert.deepEqual(errors, [])
        console.log('Share sample passed', width, colorScheme)
    } catch (error) {
        console.error(errors, await page.locator('body').innerText())
        await capture('error')
        throw error
    } finally {
        await page.close()
    }
}
