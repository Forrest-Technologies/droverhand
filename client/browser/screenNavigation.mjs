// Run after npm run browser, or pass the shared proof's build directory.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright, openMore } from './playwright.mjs'

export async function checkScreenNavigation(browser, out = fileURLToPath(new URL('../dist/browser/', import.meta.url)), fresh = false) {
    const policy = await contentSecurityPolicy()
    for (const width of fresh ? [360, 820, 1280] : [360, 1280]) for (const colorScheme of ['dark', 'light']) {
        const context = await browser.newContext({
            colorScheme, viewport: { width, height: 800 }, hasTouch: width === 360, reducedMotion: 'reduce',
        })
        try {
            await exercise(await context.newPage(), width, colorScheme, out, policy, fresh)
        } finally {
            await context.close()
        }
    }
}

async function exercise(page, width, theme, out, policy, fresh) {
    page.setDefaultTimeout(5500)
    const origin = 'https://sample.example.test'
    const errors = []
    const writes = []
    const reads = []
    const space = { id: randomUUID(), role: 'owner', kind: 'team', name: 'Sample team', slug: 'sample' }
    const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
    const bot = { id: randomUUID(), name: 'Sample scout', handle: 'sample-scout', status: 'active', model: 'sample' }
    const project = { id: randomUUID(), name: 'Sample survey ' + 'field notes '.repeat(10), instructions: '' }
    const main = { id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: '2026-12-18T12:00:00Z' }
    const side = { ...main, id: randomUUID(), projectId: project.id, isMain: false, title: 'Sample route review' }
    const shared = { ...side, id: randomUUID(), title: 'Sample group', isShared: true }
    const other = randomUUID()
    const computers = ['Sample desktop', 'Sample notebook'].map((name, index) => ({
        id: randomUUID(), name, platform: 'linux', version: null, pairedAt: main.lastActivityAt,
        connected: index === 0, lastSeenAt: null, allowRoutines: false, allowShared: false,
        folders: [{ name: 'Sample notes', path: '/sample/' + 'long-folder-name/'.repeat(8) }],
        agents: [], screen: index === 0 ? { width: 1280, height: 800, platform: 'linux' } : null,
    }))
    const password = randomUUID()
    const unavailable = randomUUID()
    const pending = randomUUID()
    const release = Promise.withResolvers()
    const base = '/api/spaces/' + space.id
    const sandbox = '/bots/' + bot.id + '/sandbox'
    const checking = Promise.withResolvers()
    let signed = false
    let empty = false
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', async route => {
        const request = route.request()
        const url = new URL(request.url())
        const name = url.pathname
        if (url.origin !== origin) {
            errors.push('Unexpected origin')
            return route.abort()
        }
        if (request.isNavigationRequest() || shellFiles.includes(name.slice(1))) return route.fulfill({
            path: path.join(out, request.isNavigationRequest() ? 'index.html' : name.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (name === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        // This person owns a space. Only the server owner can choose memory models.
        if (signed && request.method() === 'GET' && name === '/api/memory-models') return reply({}, 404)
        if (name === '/api/session') return signed ? reply(user) : reply({}, 401)
        if (name === '/api/setup') return reply({}, 404)
        if (name === '/api/register') return reply({ termsVersion: 'sample' })
        if (name === '/api/sign-in') {
            signed = request.postDataJSON().password === password
            return signed ? reply(user) : reply({}, 401)
        }
        if (name === '/api/account/appearance' && fresh) return reply({}, 404)
        if (name === '/api/account/appearance') return reply({
            themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker',
        })
        if (name === '/api/model-provider-kinds') return reply([{
            kind: 'sample', displayName: 'Sample model', keyRule: 'required', addressRule: 'fixed',
        }])
        if (name === '/api/status') return reply({}, 503)
        if (!signed || !name.startsWith(base + '/')) {
            errors.push('Unexpected request ' + name)
            return reply({}, 403)
        }
        const endpoint = name.slice(base.length)
        if (request.method() !== 'GET') writes.push(endpoint)
        reads.push(endpoint)
        if (endpoint === '/bots') return reply([bot])
        if (endpoint === sandbox) {
            if (reads.filter(name => name === sandbox).length === 1) {
                await checking.promise
                return reply({}, 503)
            }
            return reply({
                available: true, hasSandbox: true, state: 'running', desktop: true, desktopOffered: true,
                lastUsedAt: main.lastActivityAt, pauseKeepsProcesses: false, botWorking: false,
            })
        }
        if (endpoint === '/connectors') return reply(fresh ? computers : [])
        if (endpoint === '/threads') return reply([main, side])
        if (endpoint === '/projects/' + project.id + '/threads') return reply([side])
        if (endpoint === '/bots/' + bot.id + '/side-chats') return reply({ chats: [side] })
        if (endpoint === '/bots/' + bot.id + '/memory') return reply({
            enabled: true, nearlyFull: false, notes: [{
                id: randomUUID(), writtenBy: 'person', text: 'Sample note for the survey', changedAt: main.lastActivityAt,
            }],
        })
        if (endpoint === '/threads/' + unavailable) return reply({}, 403)
        if (endpoint === '/threads/' + pending) {
            await release.promise
            return reply({ ...side, id: pending })
        }
        if (endpoint === '/threads/' + shared.id) return reply(shared)
        if (endpoint === '/threads/' + shared.id + '/messages/page') {
            const row = (position, role, authorUserId, text) => ({
                id: randomUUID(), createdAt: shared.lastActivityAt, position, role, authorUserId,
                parts: [{ kind: 'text', text }],
            })
            return reply({ hasEarlier: false, messages: [
                row(1, 'user', other, 'Sample project question'),
                row(2, 'user', user.userId, 'Sample follow-up'),
                row(3, 'assistant', null, 'Sample shared answer'),
            ] })
        }
        for (const chat of [main, side]) {
            const root = '/threads/' + chat.id
            if (endpoint === root) return reply(chat)
            if (endpoint === root + '/messages/page') return reply({ hasEarlier: false, messages: [{
                id: randomUUID(), role: 'assistant', createdAt: chat.lastActivityAt, position: 1,
                parts: [{ kind: 'text', text: chat.isMain ? 'Sample main reply' : 'Sample private reply' }],
            }] })
        }
        if (endpoint === '/files' || endpoint === '/bots/' + bot.id + '/files') return reply({ entries: [], next: null })
        if (endpoint === '/skills') return reply({ skills: [], maxCharacters: null, maxSkills: null })
        if (endpoint === '/projects') return reply(empty ? [] : [project])
        if (endpoint === '/projects/' + project.id) return reply(project)
        if (endpoint.endsWith('/skill-proposals')) return reply({ proposals: [] })
        if (endpoint === '/stream') return route.fulfill({ status: 200, contentType: 'text/event-stream', body: ': sample\n\n' })
        if (endpoint === '/voice/options') return reply({ listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} })
        return reply([])
    })
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => width === 360 ? button(name).tap() : button(name).click()
    const key = name => button(name).press('Enter')
    const at = async path => {
        await page.waitForURL(origin + path)
        assert.equal(page.url(), origin + path)
        assert.deepEqual(Object.keys(await page.evaluate(() => history.state)), ['step'])
    }
    const capture = async state => {
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button]')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })), state + ' at ' + width)
        if (process.env.DROVER_NAV_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_NAV_SHOTS, (fresh ? 'office-' : '') + width + '-' + theme + '-' + state + '.png'),
        })
    }
    async function checkSettings() {
        const groups = {
            You: ['Change password', 'My reply style', 'About you', 'Notifications', 'Chat on this device', 'About', 'Sign out'],
            'This space': ['Bot defaults', 'Shared instructions', 'Approvals', 'Voice', 'Fallback models', 'Usage', 'Routines'],
            'This server': ['Status'],
        }
        if (space.role === 'owner') groups['This space'].push('Rules for all bots')
        else assert.equal(await button('Rules for all bots').count(), 0)
        if (width === 360) groups['This space'].push('Knowledge')
        for (const [name, items] of Object.entries(groups)) {
            const heading = page.getByRole('heading', { name, exact: true })
            const group = heading.locator('..')
            await heading.waitFor()
            for (const item of items) {
                assert.equal(await button(item).count(), 1, item)
                assert.equal(await group.getByRole('button', { name: item, exact: true }).count(), 1, name + ' / ' + item)
            }
            if (name === 'You') await group.getByTestId('appearance').waitFor()
            if (name === 'This space') {
                const role = group.getByText(space.role, { exact: true })
                assert.ok(await role.evaluate(node => node.scrollWidth <= node.clientWidth))
            }
            if (name === 'This server') await group.getByText(origin, { exact: true }).waitFor()
        }
    }
    const chat = '/chats/' + side.id
    const detail = '/projects/' + project.id
    try {
        await page.goto(origin + '/threads/' + side.id + '?return=https://example.invalid/#sample')
        await page.getByLabel('Email address').fill(user.email)
        await capture('sign-in')
        await at('/threads/' + side.id)
        assert.deepEqual(reads, [])
        await page.getByLabel('Password').fill(password)
        await key('Sign in')
        await page.getByTestId('chat-history').getByText('Sample private reply').waitFor()
        await at(chat)
        const menu = 'Bot menu for ' + bot.name
        const records = '/talk/' + bot.id
        const composer = page.getByTestId('chat-composer')
        const draft = 'Review the field notes before sending.'
        await composer.fill(draft)
        const botReads = () => reads.filter(name => name === '/bots' || name.startsWith('/bots/') || name === '/skills')
        const beforeMenu = botReads()
        await key(menu)
        await button('Edit bot').waitFor()
        await button('Bot chats').and(page.locator(':focus')).waitFor()
        await capture('bot-menu')
        await page.keyboard.press('Escape')
        await button('Edit bot').waitFor({ state: 'hidden' })
        await button(menu).and(page.locator(':focus')).waitFor()
        assert.deepEqual(botReads(), beforeMenu)
        await at(chat)
        await act(menu)
        await button('Files').last().press('Enter')
        await at(records + '/files')
        await page.getByText('No files exchanged with ' + bot.name + ' yet.').waitFor()
        await page.goBack()
        await at(chat)
        await page.waitForFunction(draft => document.querySelector('[data-testid=chat-composer]')?.value === draft, draft)
        await key(menu)
        await act('Memory')
        await at(records + '/memory')
        await button('Edit note').waitFor()
        await act('Refresh')
        await button('Edit note').waitFor()
        await at(records + '/memory')
        await key('Back to chat')
        await at(chat)
        await act(menu)
        await key('Computer')
        await at('/crew/' + bot.id + '/sandbox')
        await page.getByText('Checking sandbox…').waitFor()
        await capture('computer-loading')
        checking.resolve()
        await page.getByText('Couldn’t check this sandbox.', { exact: false }).waitFor()
        await capture('computer-failed')
        await act('Refresh sandbox')
        await page.getByText('Running', { exact: true }).waitFor()
        await capture('bot-computer')
        await act('Back to chat')
        await at(chat)
        await page.waitForFunction(draft => document.querySelector('[data-testid=chat-composer]')?.value === draft, draft)
        await composer.fill('')
        await page.reload()
        await page.getByTestId('chat-history').getByText('Sample private reply').waitFor()
        const visibleFocus = name => page.waitForFunction(label => {
            const node = document.activeElement
            if (node.getAttribute('aria-label') !== label) return false
            const box = node.getBoundingClientRect()
            let parent = node.parentElement
            while (parent) {
                if (getComputedStyle(parent).overflowY !== 'visible') {
                    const clip = parent.getBoundingClientRect()
                    if (box.top < clip.top - 1 || box.bottom > clip.bottom + 1) return false
                }
                parent = parent.parentElement
            }
            return box.top >= 0 && box.bottom <= innerHeight
        }, name)
        const resizeMenu = async () => {
            if (width !== 1280) return
            await key('Collapse sidebar')
            // Tab can reach the next control before the menu finishes measuring.
            await button('More').evaluate(trigger => {
                trigger.focus()
                trigger.click()
                document.querySelector('[aria-label="Settings"]').focus()
            })
            await visibleFocus('Projects')
            await page.keyboard.press('Escape')
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'More')
            await key('More')
            await button('Computers').focus()
            await page.setViewportSize({ width, height: 360 })
            await visibleFocus('Computers')
            await page.keyboard.press('Tab')
            await visibleFocus('Projects')
            await page.keyboard.press('Shift+Tab')
            await visibleFocus('Computers')
            await page.keyboard.press('Escape')
            await key('More')
            await visibleFocus('Projects')
            await page.setViewportSize({ width: 360, height: 800 })
            await button('Show sidebar').waitFor({ state: 'hidden' })
            await page.waitForFunction(() => document.activeElement !== document.body)
            await page.setViewportSize({ width, height: 800 })
            await key('Show sidebar')
        }
        await capture('chat')
        await resizeMenu()
        if (width !== 360) await openMore(page, true)
        await key('Skills')
        await button('New skill').waitFor()
        await at('/skills')
        await capture('skills')
        await resizeMenu()
        await act('Back to conversation')
        await page.getByTestId('chat-history').getByText('Sample private reply').waitFor()
        await at(chat)
        await key(/^Chat settings/)
        await act('Export')
        await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {
            configurable: true, value: { writeText: async text => { window.sampleLink = text } },
        }))
        await key('Copy link to this chat')
        await page.getByText('Copied', { exact: true }).waitFor()
        assert.equal(await page.evaluate(() => window.sampleLink), origin + chat)
        await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }))
        await act('Copy link to this chat')
        await page.getByText(origin + chat, { exact: true }).waitFor()
        await capture('copy-denied')
        await key('Close')
        if (width === 360) await act('Back to chats')
        if (width !== 360) {
            await button('Projects').waitFor()
            assert.equal(await button('More').getAttribute('aria-expanded'), 'true')
        }
        await openMore(page)
        await act('Projects')
        await button(/^Sample survey/).waitFor()
        if (width === 360) {
            await key('More')
            await button('Projects').focus()
            await page.keyboard.press('Shift+Tab')
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Computers')
            await page.keyboard.press('Tab')
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Projects')
            await page.setViewportSize({ width: 740, height: 360 })
            await page.waitForFunction(() => document.activeElement.getBoundingClientRect().bottom <= innerHeight)
            await visibleFocus('Projects')
            await page.setViewportSize({ width: 860, height: 800 })
            await button('Knowledge').waitFor()
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Projects')
            await page.setViewportSize({ width, height: 800 })
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'More')
        }
        if (width !== 360) {
            await button('Computers').focus()
            await page.setViewportSize({ width, height: 360 })
            await visibleFocus('Computers')
            await page.setViewportSize({ width, height: 800 })
            await key('New')
            const name = page.getByLabel('Project name', { exact: true })
            await name.fill('Sample unsaved project')
            await key('Crew')
            await button('Keep editing').waitFor()
            await page.keyboard.press('Enter')
            assert.equal(await name.inputValue(), 'Sample unsaved project')
            await key('Cancel')
        }
        await key(/^Sample survey/)
        await button('All projects').waitFor()
        await at(detail)
        // The wide rail can also start a personal chat outside this project.
        await button('New chat').nth(width === 360 ? 0 : 1).waitFor()
        assert.equal(await button('New chat').count(), width === 360 ? 1 : 2)
        await capture('project')
        // On a wide screen, More also has Files for the whole space.
        await button('Files').last().click()
        await button('Upload file').waitFor()
        await capture('project-files')
        await page.goBack()
        await at('/projects')
        await page.goForward()
        await at(detail)
        await key('Details')
        await act('Edit project')
        await page.getByLabel('Project name').fill('Sample unsaved change')
        if (width === 360) {
            await key('More')
            await button('Projects').focus()
            await page.keyboard.press('Shift+Tab')
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Computers')
            await page.keyboard.press('Tab')
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'Projects')
            await page.setViewportSize({ width: 740, height: 360 })
            await button('More').waitFor({ state: 'hidden' })
            await page.waitForFunction(() => document.activeElement !== document.body)
            await page.setViewportSize({ width, height: 800 })
            await key('More')
            await button('Connections').waitFor()
            await page.keyboard.press('Escape')
            await page.waitForFunction(() => document.activeElement.getAttribute('aria-label') === 'More')
        }
        await openMore(page, true)
        await key('Connections')
        const focused = name => page.waitForFunction(label =>
            document.activeElement.getAttribute('aria-label') === label, name)
        await focused('Keep editing')
        await page.keyboard.press('Enter')
        await focused('Project name')
        await at(detail)
        assert.equal(await page.getByLabel('Project name').inputValue(), 'Sample unsaved change')
        await page.goBack()
        await button('Keep editing').waitFor()
        await at(detail)
        await key('Keep editing')
        assert.equal(await page.getByLabel('Project name').inputValue(), 'Sample unsaved change')
        await page.goBack()
        await act('Discard changes')
        await at('/projects')
        await focused(width === 360 ? 'More' : 'Projects')
        await openMore(page, true)
        await key('Crew')
        await button('New bot').waitFor()
        await at('/crew')
        await capture('crew')
        if (width !== 360) {
            await page.setViewportSize({ width, height: 360 })
            await button('New chat').click({ trial: true })
            await button('Crew').click({ trial: true })
            await button('Settings').click({ trial: true })
            // A short desktop window also reserves height for the native title bar.
            await page.setViewportSize({ width, height: 288 })
            for (const name of ['Jump', 'New chat', 'Crew', 'Settings'])
                await button(name).click({ trial: true })
            const crew = await button('Crew').boundingBox()
            const more = await button('More').boundingBox()
            const settings = await button('Settings').boundingBox()
            assert.ok(crew.y >= more.y + more.height && crew.y + crew.height <= settings.y)
            await page.setViewportSize({ width, height: 800 })
        }
        await openMore(page)
        await act('Connections')
        await key('Connect a model')
        const connection = page.getByLabel('Connection name', { exact: true })
        await connection.fill('Sample unsaved connection')
        await openMore(page, true)
        await key('Projects')
        await focused('Keep editing')
        await page.keyboard.press('Enter')
        await focused('Connection name')
        assert.equal(await connection.inputValue(), 'Sample unsaved connection')
        await key('Cancel')
        await key('Tools')
        await at('/connections/tools')
        await page.reload()
        await page.getByText('Ready tool servers', { exact: true }).waitFor()
        await key('Connected')
        await button('Add tool server').waitFor()
        await capture('connections')
        await key('Add from an API description')
        const description = page.getByLabel('Or paste the description', { exact: true })
        const preview = Promise.withResolvers()
        await page.route('**/api-documents/preview', async route => {
            await preview.promise
            await route.fulfill({ status: 400, json: {} })
        })
        await description.fill('Sample unsaved description')
        await key('Read description')
        await page.getByText('Reading the API description.', { exact: true }).waitFor()
        await openMore(page, true)
        await key('Projects')
        await key('Keep editing')
        assert.equal(await description.inputValue(), 'Sample unsaved description')
        await key('Cancel')
        await key('Discard draft')
        preview.resolve()
        await key('Add tool server')
        await connection.fill('Sample unsaved server')
        await openMore(page, true)
        await key('Projects')
        await key('Keep editing')
        assert.equal(await connection.inputValue(), 'Sample unsaved server')
        await openMore(page)
        await act('Computers')
        await key('Discard draft')
        await button('Add a computer').waitFor()
        if (fresh) {
            await button('Choose the bots that can use Sample desktop').waitFor()
            await button('Remove Sample notebook').waitFor()
        } else {
            await page.getByText('No computers yet.', { exact: false }).waitFor()
        }
        await capture('computers')
        if (fresh) {
            await act('Choose the bots that can use Sample desktop')
            await key(bot.name + ', not chosen')
            await page.getByRole('switch', { name: 'Only chosen bots can use this computer' }).press('Space')
            await act('Review bot access')
            await button('Confirm bot access for Sample desktop').waitFor()
            await capture('access')
            await key('Cancel bot access change')
            await act('Back to computers')
            await key('Remove Sample notebook')
            await button('Confirm removing Sample notebook').waitFor()
            await act('Cancel removal')
        }
        await act('Settings')
        await at('/settings')
        await button('Chat on this device').waitFor()
        await checkSettings()
        await capture('settings')
        await button('Bot defaults').scrollIntoViewIfNeeded()
        await capture('space-settings')
        await button('Status').scrollIntoViewIfNeeded()
        await capture('server-settings')
        await key('Status')
        await at('/settings/status')
        await button('Close status').waitFor()
        if (width === 1280) {
            const close = await button('Close status').boundingBox()
            assert.ok(close.x > 0 && close.x < width - 700, 'Settings keeps a wide inspector beside the workspace')
        }
        await capture('status')
        await page.goBack()
        await button('Close status').waitFor({ state: 'hidden' })
        await at('/settings')
        await page.goForward()
        await button('Close status').waitFor()
        await page.keyboard.press('Escape')
        await at('/settings')
        await page.goto(origin + '/projects/' + project.id + '/chat/' + bot.id + '/' + side.id)
        await page.getByTestId('chat-history').getByText('Sample private reply').waitFor()
        await at(chat)
        await page.goto(origin + '/talk/' + bot.id)
        await page.getByTestId('chat-history').getByText('Sample main reply').waitFor()
        await at('/chats/' + main.id)
        await page.goto(origin + '/chats/' + shared.id)
        const history = page.getByTestId('chat-history')
        await history.getByText('Sample shared answer', { exact: true }).waitFor()
        for (const author of ['Member', 'You', bot.name]) {
            await history.getByText(author, { exact: true }).waitFor()
        }
        assert.equal(await history.getByRole('button', { name: /^Message actions,/ }).count(), 3)
        assert.equal(await page.getByText('Sample private reply', { exact: true }).count(), 0)
        await capture('shared')
        await act(menu)
        await act('Bot chats')
        await at(records + '/side')
        await button('Main chat').waitFor()
        await button('Delete ' + side.title).waitFor()
        await capture('side')
        await act('Delete ' + side.title)
        await button('Delete side chat').waitFor()
        await key('Keep chat')
        await button('Delete ' + side.title).waitFor()
        await button('Files').last().press('Enter')
        await at(records + '/files')
        await page.getByText('No files exchanged with ' + bot.name + ' yet.').waitFor()
        await act('Memory')
        await at(records + '/memory')
        await button('Edit note').waitFor()
        await capture('memory')
        await key('Edit note')
        const note = page.getByLabel('Memory note', { exact: true })
        assert.equal(await note.inputValue(), 'Sample note for the survey')
        await note.fill('Sample unsaved note')
        if (width === 1280) {
            await page.setViewportSize({ width: 820, height: 800 })
            assert.equal(await note.inputValue(), 'Sample unsaved note')
            await page.setViewportSize({ width, height: 800 })
        }
        await act('Cancel')
        await page.getByText('Sample note for the survey', { exact: true }).waitFor()
        await key('Conversations')
        await at(records + '/side')
        await page.goto(origin + '/chats/' + pending)
        await page.getByLabel('Loading', { exact: true }).first().waitFor()
        await capture('loading')
        await openMore(page)
        await act('Crew')
        release.resolve()
        await button('New bot').waitFor()
        await at('/crew')
        await page.goto(origin + '/chats/' + unavailable)
        await button('Open chats').waitFor()
        if (width === 1280) await button(/^Sample scout,/).waitFor()
        await capture('denied')
        assert.ok(!reads.includes('/threads/' + unavailable + '/messages/page'))
        await key('Open chats')
        await page.goto(origin + '/chats/invalid')
        await button('Open chats').waitFor()
        await at('/not-found')
        await act('Open chats')
        await page.goto(origin + '/tools')
        await page.getByText('Ready tool servers', { exact: true }).waitFor()
        await key('Connected')
        await button('Add tool server').waitFor()
        await at('/connections/tools')
        space.role = 'member'
        await page.goto(origin + '/bots/' + bot.id)
        await button('Open crew').waitFor()
        assert.ok(!reads.includes('/bots/' + bot.id + '/definition'))
        await key('Open crew')
        user.displayName = 'Sample member ' + 'with a long name '.repeat(8).trim()
        space.name = 'Sample team ' + 'with a long name '.repeat(8).trim()
        await page.goto(origin + '/settings/rules')
        await button('Open settings').waitFor()
        assert.equal(await button('Rules for all bots').count(), 0)
        await key('Open settings')
        await at('/settings')
        await checkSettings()
        await capture('member-settings')
        await act('Status')
        await page.getByText('Only space owners and admins can see health checks.').waitFor()
        await key('Close status')
        await at('/settings')
        empty = true
        if (width !== 360) {
            await button('Projects').waitFor()
            assert.equal(await button('More').getAttribute('aria-expanded'), 'true')
        }
        await openMore(page)
        await act('Projects')
        await page.getByText('Create a project to group related chats.').waitFor()
        await capture('empty')
        for (const [place, words] of [['Files', 'No files yet'], ['Pages', 'No pages yet']]) {
            await openMore(page, true)
            await key(place)
            await page.getByText(words, { exact: true }).waitFor()
            await at('/' + place.toLowerCase())
            if (width !== 360) assert.equal(await button('More').getAttribute('aria-expanded'), 'true')
            await capture(place.toLowerCase())
        }
        assert.deepEqual(errors, [])
        assert.ok(writes.every(name => name.endsWith('/seen')))
    } catch (error) {
        console.error(width, theme, new URL(page.url()).pathname, errors, (await page.locator('body').innerText()).slice(0, 500))
        throw error
    } finally {
        checking.resolve()
        release.resolve()
    }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkScreenNavigation(browser)
        await checkScreenNavigation(browser, undefined, true)
        console.log('Screen navigation passed with saved and default themes, including tablet, dark and light.')
    } finally {
        await browser.close()
    }
}
