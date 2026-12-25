// Jump uses the normal signed-in workspace with sample bots and conversations.
import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { conversationHost, within } from './findHost.mjs'

export const checkJump = (browser, out) => within(150, 'Jump', async () => {
    for (const width of [360, 1280]) for (const colorScheme of ['dark', 'light']) {
        const phone = width === 360
        const page = await browser.newPage({
            viewport: { width, height: 800 }, colorScheme, hasTouch: phone, reducedMotion: 'reduce', serviceWorkers: 'block',
        })
        page.setDefaultTimeout(5000)
        const host = conversationHost(page, out, { holdSignals: true })
        const button = name => page.getByRole('button', { name, exact: true })
        const option = name => page.getByRole('dialog', { name: 'Jump' }).getByRole('button', { name, exact: true })
        const act = item => phone ? item.tap() : item.click()
        const field = page.getByRole('textbox', { name: 'Jump to' })
        const shot = async name => {
            if (process.env.DROVER_JUMP_SHOTS) await page.screenshot({
                path: path.join(process.env.DROVER_JUMP_SHOTS, name + '-' + width + '-' + colorScheme + '.png'),
            })
        }
        try {
            host.other.name += ' sample'.repeat(16)
            host.other.status = 'paused'
            await host.start()
            const searches = []
            let threads = 0
            let fail = false
            let hold
            await page.route(host.origin + '/api/**', async route => {
                const request = route.request()
                const name = new URL(request.url()).pathname
                if (name.endsWith('/skills')) return route.fulfill({ json: { skills: [], maxSkills: null, maxCharacters: null } })
                if (name.endsWith('/threads')) {
                    threads++
                    if (hold) await hold.promise
                    if (fail) return route.fulfill({ status: 503, json: {} })
                }
                if (name.endsWith('/main-thread')) return route.fulfill({ json: host.thread })
                if (name.endsWith('/threads/search')) searches.push(request.postDataJSON().query)
                return route.fallback()
            })
            await shot('chat')
            await button('Jump').focus()
            await page.keyboard.press('Control+k')
            await field.waitFor()
            await option(host.bot.name + ', ' + host.bot.handle).waitFor()
            await shot('recent')
            await page.keyboard.press('Escape')
            await field.waitFor({ state: 'hidden' })
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Jump')
            await page.keyboard.press('Meta+k')
            await field.waitFor()
            await page.keyboard.press('Meta+k')
            await field.waitFor({ state: 'hidden' })
            await act(button('Jump'))
            await field.fill('sample')
            const chat = option(host.second.title + ', ' + host.bot.name)
            await chat.waitFor()
            const loaded = threads
            await field.fill('sample s')
            await field.fill('sample')
            await option(host.other.name + ', ' + host.other.handle + ', Paused').waitFor()
            await shot('results')
            assert.equal(threads, loaded)
            assert.deepEqual(searches, [])
            await field.press('End')
            await field.press('ArrowUp')
            await field.press('Enter')
            await page.waitForURL('**/chats/' + host.second.id)
            await page.keyboard.press('Control+k')
            await field.fill('projects')
            await act(option('Projects'))
            await page.waitForURL('**/projects')
            await page.keyboard.press('Control+k')
            await field.fill('scout')
            await act(option(host.bot.name + ', ' + host.bot.handle))
            await page.waitForURL('**/chats/' + host.thread.id)
            await page.getByTestId('chat-history').waitFor()
            await page.waitForFunction(() => document.activeElement !== document.body)
            await act(button('Jump'))
            await field.fill('a')
            const more = page.getByRole('button', { name: /^Show all \d+ settings$/ })
            await more.waitFor()
            assert.equal(await option('Usage').count(), 0)
            await act(more)
            await option('Usage').waitFor()
            await field.fill('chat device')
            await field.press('Enter')
            await button('Close chat preferences').waitFor()
            await page.goBack()
            await page.waitForURL('**/chats/' + host.thread.id)
            await page.getByTestId('chat-history').waitFor()
            await act(button('Jump'))
            await field.fill('skills')
            await act(option('Skills'))
            await page.waitForURL('**/skills')
            await button('New skill').waitFor()
            await act(button('Back to conversation'))
            await page.waitForURL('**/chats/' + host.thread.id)
            for (const [term, opened] of [['notifications', 'Close notifications'], ['About', 'Close About']]) {
                await act(button('Jump'))
                await field.fill(term)
                await act(option(term === 'About' ? 'About' : 'Notifications'))
                await act(button(opened))
                await page.waitForURL('**/settings')
            }
            await act(button('Jump'))
            await field.fill('theme')
            await field.press('Enter')
            await page.waitForURL('**/settings/appearance')
            await page.waitForFunction(() => {
                const control = document.querySelector('[aria-label="Choose theme"]')
                if (!control) return false
                const box = control.getBoundingClientRect()
                return box.y >= 0 && box.bottom <= innerHeight
            })
            await shot('appearance')
            await act(button('Jump'))
            await field.fill('crew')
            await field.press('ArrowDown')
            await field.press('Home')
            await field.press('Enter')
            await button('New bot').waitFor()
            await page.waitForFunction(() => document.activeElement !== document.body)
            await act(button('New bot'))
            await act(button('Start blank'))
            const name = page.getByLabel('Bot name', { exact: true })
            await name.fill('Sample unsaved name')
            for (const answer of ['Keep editing', 'Discard changes']) {
                await page.keyboard.press('Control+k')
                await field.fill('settings')
                await field.press('Enter')
                await act(button(answer))
                if (answer === 'Keep editing') {
                    assert.equal(await name.inputValue(), 'Sample unsaved name')
                    await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Bot name')
                }
            }
            await page.waitForURL('**/settings')
            await button('Chat on this device').waitFor()
            hold = Promise.withResolvers()
            fail = true
            await act(button('Jump'))
            await field.fill('scout')
            await option(host.bot.name + ', ' + host.bot.handle).waitFor()
            await shot('loading')
            hold.resolve()
            hold = undefined
            await page.getByText('Couldn’t load chats.').waitFor()
            await shot('failed')
            fail = false
            await act(option('Try again'))
            await field.fill('short sample')
            await chat.waitFor()
            await act(chat)
            await page.waitForURL('**/chats/' + host.second.id)
            await act(button('Jump'))
            await field.fill('missing '.repeat(30).trim())
            await page.getByText('No matching destinations.', { exact: true }).waitFor()
            await field.press('Enter')
            await shot('empty')
            await field.fill('missing')
            assert.deepEqual(searches, [])
            await act(button('Search messages for “missing”'))
            await page.getByRole('textbox', { name: 'Search messages' }).waitFor()
            assert.deepEqual(searches, ['missing'])
            host.user.spaces[0].role = 'member'
            await host.open(host.thread)
            await page.getByTestId('chat-history').waitFor()
            await act(button('Jump'))
            await field.fill('status')
            await page.getByText('No matching destinations.', { exact: true }).waitFor()
            assert.equal(await option('Status').count(), 0)
            await act(button('Close Jump'))
            assert.deepEqual(host.errors.filter(text => !text.includes('503')), [])
        } catch (error) {
            console.error(width, colorScheme, host.errors, page.url(), (await page.locator('body').innerText()).slice(-520))
            await shot('error')
            throw error
        } finally {
            await page.close()
        }
    }
})

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkJump(browser)
        console.log('Jump passed at 360 and 1280 px, dark and light.')
    } finally {
        await browser.close()
    }
}
