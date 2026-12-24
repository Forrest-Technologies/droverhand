// Skills from the library to a sent message. Run after npm run browser, or pass the shared proof's build.
// Set DROVER_SKILL_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

export async function checkSkills(browser, out = fileURLToPath(new URL('../dist/browser/', import.meta.url))) {
    const policy = await contentSecurityPolicy()
    await Promise.all([360, 1280].flatMap(width => ['dark', 'light'].map(async colorScheme => {
        const context = await browser.newContext({
            colorScheme, viewport: { width, height: 800 }, hasTouch: width === 360, reducedMotion: 'reduce',
        })
        try {
            await exercise(await context.newPage(), width, colorScheme, out, policy)
        } finally {
            await context.close()
        }
    })))
}

async function exercise(page, width, theme, out, policy) {
    page.setDefaultTimeout(8000)
    const origin = 'https://sample.example.test'
    const errors = []
    const writes = []
    const space = { id: randomUUID(), role: 'owner', kind: 'team', name: 'Sample team', slug: 'sample' }
    const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
    const connection = randomUUID()
    const bot = {
        id: randomUUID(), name: 'Sample scout', handle: 'sample-scout', status: 'active', model: 'sample-planner',
        instructions: 'Report trail conditions.', descriptionForBots: 'Checks trail reports', modelConnectionId: connection,
        avatar: { liveFace: false }, modelSettings: { webSearch: 'off' }, memorySettings: { compaction: 'summarization' },
        sandboxPolicy: 'none', sandboxSettings: { network: 'off', allowedHosts: [] }, sandboxSharedWith: [],
        depth: 0, buildLimits: {}, runLimits: { maxSteps: 20 },
    }
    const other = { ...bot, id: randomUUID(), name: 'Sample archivist with a long name', handle: 'sample-archivist' }
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: '2026-12-22T12:00:00Z' }
    const base = '/api/spaces/' + space.id
    const skills = []
    const on = new Map([[bot.id, new Set()], [other.id, new Set()]])
    const messages = []
    const loading = Promise.withResolvers()
    let failing = true
    let refuse = ''
    let maxSkills = null
    let maxCharacters = 20000
    page.on('pageerror', error => errors.push(error.message))
    const brief = ({ id, name, description }) => ({ id, name, description })
    const botsWith = id => [...on].filter(([, ids]) => ids.has(id)).map(([owner]) => owner)
    const detail = skill => ({ ...skill, botIds: botsWith(skill.id), updatedAt: '2026-12-22T12:00:00Z',
        document: `---\nname: ${skill.name}\ndescription: ${skill.description}\n---\n\n${skill.steps}\n` })
    function answer(endpoint, method, body) {
        const [, root, id, part, item] = endpoint.split('/')
        if (root === 'skills') {
            if (method !== 'GET' && refuse) return [{ title: refuse }, 409]
            if (!id && method === 'GET') return [{ maxCharacters, maxSkills: null,
                skills: skills.map(skill => ({ ...brief(skill), botCount: botsWith(skill.id).length })) }]
            if (!id) {
                skills.push({ id: randomUUID(), ...body })
                return [detail(skills.at(-1)), 201]
            }
            const at = skills.findIndex(skill => skill.id === id)
            if (method === 'DELETE') {
                skills.splice(at, 1)
                for (const ids of on.values()) ids.delete(id)
                return [null, 204]
            }
            if (method === 'PUT') skills[at] = { id, ...body }
            return [detail(skills[at])]
        }
        if (root === 'bots' && part === 'skills') {
            const ids = on.get(id)
            if (method === 'GET') return [{ maxSkills, skills: skills.filter(skill => ids.has(skill.id)).map(brief) }]
            if (method === 'PUT') ids.add(item)
            else ids.delete(item)
            return [null, 204]
        }
    }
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
        const reply = (json, status = 200) => status === 204 ? route.fulfill({ status }) : route.fulfill({ json, status })
        if (name === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (name === '/api/session') return reply(user)
        if (name === '/api/setup') return reply({}, 404)
        if (name === '/api/account/appearance') return reply({
            themeId: 'front-office', mode: 'system', accent: 'theme', liveness: 'trail-ticker',
        })
        if (!name.startsWith(base + '/')) return reply({}, 503)
        const endpoint = name.slice(base.length)
        const method = request.method()
        const body = method === 'GET' || !request.postData() ? undefined : request.postDataJSON()
        if (method !== 'GET' && !endpoint.endsWith('/seen')) writes.push({ method, endpoint, body })
        if (endpoint === '/skills' && method === 'GET' && failing) {
            await loading.promise
            failing = false
            return reply({}, 503)
        }
        if (endpoint.endsWith('/download')) return route.fulfill({ contentType: 'application/zip',
            headers: { 'content-disposition': 'attachment; filename="export-report.zip"' }, body: Buffer.from('PK') })
        const answered = answer(endpoint, method, body)
        if (answered) return reply(...answered)
        if (endpoint === '/bots') return reply([bot, other])
        if (endpoint === '/bots/' + bot.id + '/definition') return reply(bot)
        if (endpoint === '/threads') return reply([thread])
        if (endpoint === '/threads/' + thread.id) return reply(thread)
        if (endpoint === '/threads/' + thread.id + '/messages/page') return reply({ hasEarlier: false, messages })
        if (endpoint === '/threads/' + thread.id + '/messages') {
            if (refuse) return reply({ title: refuse }, 400)
            messages.push({ id: randomUUID(), threadId: thread.id, role: 'user', authorUserId: user.userId, runId: randomUUID(),
                createdAt: new Date().toISOString(), position: messages.length + 1, parts: split(body, skills) })
            return reply({ message: messages.at(-1), run: { id: messages.at(-1).runId, threadId: thread.id } }, 202)
        }
        if (endpoint === '/stream' || endpoint.endsWith('/events')) return route.fulfill({
            contentType: 'text/event-stream', body: ': sample\n\n' })
        if (endpoint === '/voice/options') return reply({ listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} })
        if (endpoint === '/model-connections') return reply([{ id: connection, name: 'Sample connection', status: 'ready', kind: 'sample', hasKey: false }])
        if (endpoint === '/approvals') return reply({ level: 'ask', inForce: 'ask', locked: false, available: ['ask'] })
        if (endpoint === '/bot-defaults') return reply({ defaults: {
            memoryEnabled: false, memoryChangeable: true, sandboxChangeable: true, limitsChangeable: true,
        } })
        if (endpoint.endsWith('/limits/options')) return reply({ maxSteps: 40 })
        return reply([])
    })
    const narrow = width === 360
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => narrow ? button(name).tap() : button(name).click()
    const key = name => button(name).press('Enter')
    const text = words => page.getByText(words, { exact: true })
    const field = name => page.getByLabel(name, { exact: true })
    const focused = locator => locator.evaluate(node => node === document.activeElement)
    async function capture(state) {
        // An inline link in a sentence is as tall as its line. Every other control is a full target.
        const small = await page.evaluate(() => {
            const wide = document.documentElement.scrollWidth > innerWidth ? ['sideways scroll'] : []
            return [...wide, ...[...document.querySelectorAll('[role=button],[role=option],[role=switch],input,textarea')]
                .filter(node => {
                    const box = node.getBoundingClientRect()
                    return box.width && (box.left < -1 || box.right > innerWidth + 1 || box.height < 44)
                }).map(node => node.getAttribute('aria-label'))]
        })
        assert.deepEqual(small, [], state + ' at ' + width)
        if (process.env.DROVER_SKILL_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_SKILL_SHOTS, `${state}-${width}-${theme}.png`),
        })
    }
    const last = () => writes.at(-1)
    try {
        // The library: loading, failed, empty, then a skill written with the keyboard.
        await page.goto(origin + '/connections/skills')
        await text('Loading skills…').waitFor()
        await capture('library-loading')
        loading.resolve()
        await button('Try again').waitFor()
        await capture('library-failed')
        await key('Try again')
        await text('No skills yet').waitFor()
        await capture('library-empty')
        await key('New skill')
        await text('Enter a name.').waitFor()
        assert.ok(await button('Save skill').isDisabled())
        await field('Name').pressSequentially('Export Report')
        assert.equal(await field('Name').inputValue(), 'export-report')
        await text('Lowercase letters, numbers and hyphens. People type @export-report to use it.').waitFor()
        await text('Say when to use it.').waitFor()
        await field('When to use it').fill('Exports the monthly sales report. Use when someone asks for the report, its numbers or the file.')
        await text('Write the steps.').waitFor()
        await capture('editor-new')
        if (!narrow) {
            const steps = field('Steps')
            const draft = 'Review the latest report before exporting the file.\n'.repeat(30)
            await steps.fill(draft)
            await steps.evaluate(node => node.setSelectionRange(10, 17))
            const fields = { name: await field('Name').elementHandle(), steps: await steps.elementHandle(),
                description: await field('When to use it').elementHandle() }
            for (const size of [width, 1024, 820, width]) {
                await page.setViewportSize({ width: size, height: 800 })
                await page.waitForFunction(({ name, steps, description, size }) => {
                    const left = name.getBoundingClientRect()
                    const right = steps.getBoundingClientRect()
                    const usage = description.getBoundingClientRect()
                    if (size === 1280) return right.left > left.right && right.height >= 500 && left.top === right.top
                    if (size === 1024) return usage.left > left.right && right.top > usage.bottom && right.width >= 650
                    return usage.top > left.bottom && right.top > usage.bottom && right.width >= 500 && right.right <= innerWidth
                }, { ...fields, size })
                assert.equal(await focused(steps), true)
                assert.equal(await steps.inputValue(), draft)
                assert.deepEqual(await steps.evaluate(node => [node.selectionStart, node.selectionEnd]), [10, 17])
            }
            assert.ok(await steps.evaluate(node => {
                const style = getComputedStyle(node)
                return parseFloat(style.fontSize) >= 17 && parseFloat(style.lineHeight) >= 26
            }))
            await capture('editor-resized')
        }
        await field('Steps').fill('1. Open the reports page.\n2. Choose last month.\n3. Export the file and post its link.')
        refuse = 'Another skill is already named export-report.'
        await act('Save skill')
        await page.getByRole('alert').getByText(refuse).waitFor()
        await capture('editor-refused')
        refuse = ''
        await key('Save skill')
        await text('Skill saved.').waitFor()
        assert.equal(await page.getByText('characters').count(), 0)
        maxCharacters = 200
        await act('Bots with this skill (0)')
        const toggle = page.getByRole('switch', { name: 'export-report for ' + other.name, exact: true })
        await toggle.press('Space')
        await button('Bots with this skill (1)').waitFor()
        await page.getByRole('switch', { name: 'export-report for ' + bot.name, exact: true }).click()
        await button('Bots with this skill (2)').waitFor()
        assert.deepEqual(last(), { method: 'PUT', endpoint: `/bots/${bot.id}/skills/${skills[0].id}`, body: undefined })
        await capture('editor-bots')

        // Leaving with a change asks first.
        await field('Steps').fill('Something else')
        await key('Cancel')
        await text('Discard this draft?').waitFor()
        await act('Keep editing')
        assert.equal(await field('Steps').inputValue(), 'Something else')
        await key('Back to skills')
        await act('Discard draft')
        await button(/^export-report, .*, 2 bots$/).waitFor()
        skills.push({ id: randomUUID(), name: 'triage-new-issues', description: 'Sorts new issues by area. Use when an issue has no label.', steps: 'Read it.' })
        await act('Reload saved connections')
        await button(/^triage-new-issues, .*, No bots$/).waitFor()
        await key('More for export-report')
        await capture('library-more')
        const saving = page.waitForEvent('download')
        await act('Download export-report')
        assert.equal((await saving).suggestedFilename(), 'export-report.zip')
        await text('Saved export-report.zip.').waitFor()
        await act('More for export-report')
        await key('Edit export-report')
        await page.getByText(/^\d+ of 200 characters$/).waitFor()
        await capture('editor-near-limit')
        await key('Cancel')

        // Removing says who loses it, and Cancel keeps it.
        await act('More for export-report')
        await key('Remove export-report')
        await text('Remove export-report?').waitFor()
        await text(`2 bots lose it: ${bot.name}, ${other.name}.`).waitFor()
        await capture('remove')
        await key('Cancel')
        assert.equal(skills.length, 2)
        await act('More for triage-new-issues')
        await act('Remove triage-new-issues')
        await key('Remove')
        await text('Removed triage-new-issues.').waitFor()
        assert.equal(last().method, 'DELETE')
        skills.push({ id: randomUUID(), name: 'triage-new-issues', description: 'Sorts new issues by area. Use when an issue has no label.', steps: 'Read it.' })

        // One bot's switches, then its limit.
        await page.goto(origin + '/crew/' + bot.id)
        if (!narrow) {
            const instructions = field('What should this bot do?')
            await instructions.waitFor()
            assert.ok(await instructions.evaluate(node => {
                const style = getComputedStyle(node)
                return node.clientHeight >= 320 && node.clientWidth >= 550 &&
                    parseFloat(style.fontSize) >= 17 && parseFloat(style.lineHeight) >= 26
            }))
            await instructions.focus()
            await page.setViewportSize({ width: 820, height: 800 })
            await button('Back to profile').waitFor()
            assert.ok(await focused(instructions))
            await page.setViewportSize({ width, height: 800 })
            await button('Back to crew').waitFor()
            assert.ok(await focused(instructions))
        }
        await act(/^Skills, 1 skill$/)
        await page.getByRole('switch', { name: 'triage-new-issues for ' + bot.name, exact: true }).press('Space')
        await page.waitForFunction(() => document.querySelectorAll('[role=switch][aria-checked=true]').length === 2)
        await capture('bot-skills')
        maxSkills = 1
        on.get(bot.id).delete(skills.at(-1).id)
        await page.reload()
        await act(/^Skills, 1 skill$/)
        await text('This bot has the most skills this server allows (1).').waitFor()
        assert.ok(await page.getByRole('switch', { name: 'triage-new-issues for ' + bot.name, exact: true }).isDisabled())
        await capture('bot-skills-full')
        await key('Manage skills')
        await page.waitForURL(origin + '/connections/skills')
        maxSkills = null
        on.get(bot.id).add(skills.at(-1).id)

        // The composer: keys move and insert, Escape keeps the text, Backspace takes a whole name.
        await page.goto(origin + '/chats/' + thread.id)
        const composer = page.getByTestId('chat-composer')
        const options = page.getByRole('option')
        await composer.click()
        await composer.pressSequentially('Please @')
        await page.waitForFunction(() => document.querySelectorAll('[role=option]').length === 2)
        await capture('composer-list')
        const active = () => composer.evaluate(node =>
            document.getElementById(node.getAttribute('aria-activedescendant'))?.getAttribute('aria-label')?.split(',')[0])
        assert.equal(await active(), '@export-report')
        await composer.press('ArrowDown')
        assert.equal(await active(), '@triage-new-issues')
        await composer.press('ArrowUp')
        await composer.press('Escape')
        assert.equal(await options.count(), 0)
        assert.equal(await composer.inputValue(), 'Please @')
        await composer.press('Backspace')
        await composer.pressSequentially('@tri')
        await options.first().waitFor()
        assert.equal(await options.count(), 1)
        await composer.press('Tab')
        assert.equal(await composer.inputValue(), 'Please @triage-new-issues ')
        assert.ok(await focused(composer))
        await composer.press('Backspace')
        await composer.press('Backspace')
        assert.equal(await composer.inputValue(), 'Please ')
        await composer.pressSequentially('run @exp')
        if (narrow) await options.first().tap()
        else await options.first().click()
        assert.equal(await composer.inputValue(), 'Please run @export-report ')
        assert.ok(await focused(composer))
        // An edit before the name, an emoji, and a second name typed whole.
        await composer.press('Home')
        await composer.pressSequentially('👍 ')
        await composer.press('End')
        await composer.pressSequentially('then @triage-new-issues now')
        const words = '👍 Please run @export-report then @triage-new-issues now'
        assert.equal(await composer.inputValue(), words)
        await capture('composer-draft')

        // The draft and its names survive a reload, and a refusal gives both back.
        await page.reload()
        await page.waitForFunction(words => document.querySelector('[data-testid=chat-composer]')?.value === words, words)
        refuse = 'This bot does not have that skill.'
        await act('Send')
        await page.getByText(refuse).waitFor()
        assert.equal(await composer.inputValue(), words)
        await capture('composer-refused')
        refuse = ''
        const [report, triage] = skills
        const expected = [
            { kind: 'skill', id: report.id, start: words.indexOf('@export'), length: 14 },
            { kind: 'skill', id: triage.id, start: words.indexOf('@triage'), length: 18 },
        ]
        assert.deepEqual(last().body, { text: words, references: expected })
        await key('Try again')
        // Sending waits for the conversation to load again.
        await page.waitForFunction(() => document.querySelector('[aria-label=Send]')?.getAttribute('aria-disabled') !== 'true')
        await key('Send')
        const link = page.getByRole('link', { name: 'Open the skill export-report', exact: true })
        await link.waitFor()
        assert.deepEqual(last().body, { text: words, references: expected })
        await capture('sent-message')

        // Pasted text never selects a name.
        messages.at(-1).runId = undefined
        await page.reload()
        await link.waitFor()
        await composer.click()
        await composer.evaluate(node => {
            node.focus()
            document.execCommand('insertText', false, '@export-report ')
        })
        assert.equal(await options.count(), 0)
        await key('Send')
        await page.waitForFunction(() => document.querySelector('[data-testid=chat-composer]')?.value === '')
        assert.deepEqual(last().body, { text: '@export-report ' })

        // The name opens its skill. A member reads it and has nothing to edit.
        await link.press('Enter')
        await page.waitForURL(origin + '/connections/skills')
        await text('Edit export-report').waitFor()
        space.role = 'member'
        await page.goto(origin + '/connections/skills')
        await button(/^export-report, /).waitFor()
        assert.equal(await button('New skill').count(), 0)
        await act('More for export-report')
        assert.equal(await button('Edit export-report').count() + await button('Remove export-report').count(), 0)
        await button('Download export-report').waitFor()
        await key(/^export-report, /)
        await button('Download skill').waitFor()
        assert.equal(await field('Steps').count() + await button('Save skill').count(), 0)
        await capture('member-reading')
        assert.deepEqual(errors, [])
    } catch (error) {
        console.error(width, theme, new URL(page.url()).pathname, errors, (await page.locator('body').innerText()).slice(0, 900))
        if (process.env.DROVER_SKILL_SHOTS) await page.screenshot({
            path: path.join(process.env.DROVER_SKILL_SHOTS, `failed-${width}-${theme}.png`) })
        throw error
    }
}

// The server's stored parts: the words around each name, and the name with its skill.
function split({ text, references = [] }, skills) {
    const parts = []
    let from = 0
    for (const { id, start, length } of references) {
        if (start > from) parts.push({ kind: 'text', text: text.slice(from, start) })
        parts.push({ kind: 'skill_reference', skillReference: { skillId: id, name: skills.find(skill => skill.id === id).name } })
        from = start + length
    }
    if (from < text.length) parts.push({ kind: 'text', text: text.slice(from) })
    return parts
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkSkills(browser)
        console.log('Skills passed at 360 and 1280 px, dark and light.')
    } finally {
        await browser.close()
    }
}
