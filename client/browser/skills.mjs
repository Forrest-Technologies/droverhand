// Skills from the library to a sent message. Run after npm run browser, or pass the shared proof's build.
// Set DROVER_SKILL_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { within } from './findHost.mjs'
import { chromiumPath, loadPlaywright, openMore } from './playwright.mjs'
import { everySize, skillHost } from './skillHost.mjs'
import { checkSkillImport } from './skillImport.mjs'
import { checkSkillProposals } from './skillProposals.mjs'

export async function checkSkills(browser, out) {
    await within(420, 'The skill check', async () => {
        await everySize(browser, exercise, out)
        await checkSkillImport(browser, out)
        await checkSkillProposals(browser, out)
    })
}

async function exercise(page, size) {
    const { width } = size
    let peers
    const skills = []
    const on = new Map()
    const loading = Promise.withResolvers()
    let failing = true
    let refuse = ''
    let maxSkills = null
    let maxCharacters = 20000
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
    const host = await skillHost(page, size, async ({ endpoint, method, body }) => {
        if (endpoint === '/bots' && peers) return [[bot, ...peers]]
        if (endpoint === '/skills' && method === 'GET' && failing) {
            await loading.promise
            failing = false
            return [{}, 503]
        }
        if (endpoint.endsWith('/download')) return { contentType: 'application/zip',
            headers: { 'content-disposition': 'attachment; filename="export-report.zip"' }, body: Buffer.from('PK') }
        if (endpoint === '/threads/' + thread.id + '/messages') {
            if (refuse) return [{ title: refuse }, 400]
            messages.push({ id: randomUUID(), threadId: thread.id, role: 'user', authorUserId: user.userId, runId: randomUUID(),
                createdAt: new Date().toISOString(), position: messages.length + 1, parts: split(body, skills) })
            return [{ message: messages.at(-1), run: { id: messages.at(-1).runId, threadId: thread.id } }, 202]
        }
        return answer(endpoint, method, body)
    })
    const { origin, space, user, bot, other, thread, messages, errors, narrow, button, text, field, act, key, capture, last } = host
    on.set(bot.id, new Set()).set(other.id, new Set())
    const focused = locator => locator.evaluate(node => node === document.activeElement)
    try {
        // The library: loading, failed, empty, then a skill written with the keyboard.
        const chat = origin + '/chats/' + thread.id
        const composer = page.getByTestId('chat-composer')
        await page.goto(chat)
        await composer.fill('Please check the sample report.')
        await capture('chat-before-skills')
        if (!narrow) await openMore(page)
        await act('Skills')
        await page.waitForURL(origin + '/skills')
        await text('Loading skills…').waitFor()
        await capture('library-loading')
        loading.resolve()
        await button('Try again').waitFor()
        assert.equal(await button('Reload skills').count(), 0)
        await capture('library-failed')
        await key('Try again')
        await text('No skills yet').waitFor()
        await capture('library-empty')
        await key('Back to conversation')
        await page.waitForURL(chat)
        await page.waitForFunction(() =>
            document.querySelector('[data-testid=chat-composer]')?.value === 'Please check the sample report.')
        await composer.fill('')
        if (!narrow) await openMore(page, true)
        await key('Skills')
        await text('No skills yet').waitFor()
        await page.goBack()
        await page.waitForURL(chat)
        await composer.waitFor()
        if (narrow) await act('Back to chats')
        await openMore(page, true)
        await key('Crew')
        await button('New bot').waitFor()
        await capture('crew-before-skills')
        if (!narrow) await openMore(page, true)
        await key('Skills')
        await page.waitForURL(origin + '/skills')
        await text('No skills yet').waitFor()
        assert.equal(await button('Back to conversation').count(), 0)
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
        await act('Reload skills')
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

        // Go straight to the current bot, then back to the same chat.
        const conversation = origin + '/chats/' + thread.id
        const menu = 'Bot menu for ' + bot.name
        if (narrow) space.role = 'admin'
        await page.goto(conversation)
        await key(menu)
        await act('Edit bot')
        await page.waitForURL(origin + '/crew/' + bot.id)
        await button(/^Skills, 1 skill$/).waitFor()
        if (!narrow) {
            const instructions = field('What should this bot do?')
            await instructions.fill('Review the route together.')
            await key('Back to chat')
            await act('Keep editing')
            assert.equal(await instructions.inputValue(), 'Review the route together.')
            await act('Back to chat')
            await key('Discard changes')
        } else await key('Back to chat')
        await page.waitForURL(conversation)
        await act(menu)
        await key('Bot skills')
        await page.waitForURL(origin + '/crew/' + bot.id + '/skills')
        const assigned = page.getByRole('switch', { name: 'export-report for ' + bot.name, exact: true })
        await assigned.waitFor()
        assert.ok(await assigned.isChecked())
        await capture('conversation-skills')
        await assigned.press('Space')
        await page.waitForFunction(() => !document.querySelector('[role=switch][aria-checked=true]'))
        assert.equal(last().method, 'DELETE')
        assert.equal(on.get(bot.id).size, 0)
        await assigned.click()
        await page.waitForFunction(() => document.querySelector('[role=switch][aria-checked=true]'))
        assert.equal(last().method, 'PUT')
        assert.equal(on.get(bot.id).size, 1)
        await page.reload()
        await assigned.waitFor()
        assert.ok(await assigned.isChecked())

        // One bot's switches, then its limit.
        space.role = 'owner'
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
        await page.waitForURL(origin + '/skills')
        maxSkills = null
        on.get(bot.id).add(skills.at(-1).id)

        // The composer: keys move and insert, Escape keeps the text, Backspace takes a whole name.
        await page.goto(chat)
        const options = page.getByRole('option')
        await composer.click()
        await composer.pressSequentially('Please @')
        await page.waitForFunction(() => document.querySelectorAll('[role=option]').length === 3)
        await capture('composer-list')
        const active = () => composer.evaluate(node =>
            document.getElementById(node.getAttribute('aria-activedescendant'))?.getAttribute('aria-label')?.split(',')[0])
        assert.equal(await active(), 'Bot ' + other.name)
        for (let index = 0; index < 3; index++)
            assert.ok((await options.nth(index).getAttribute('aria-label')).endsWith((index + 1) + ' of 3'))
        await composer.press('ArrowDown')
        assert.equal(await active(), 'Skill export-report')
        await composer.press('ArrowDown')
        assert.equal(await active(), 'Skill triage-new-issues')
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

        // Deleting a reference in a sent message leaves the caret where the name was.
        messages.at(-1).runId = undefined
        await page.reload()
        await link.waitFor()
        await page.getByRole('button', { name: /^Message actions, your message/ }).last().press('Enter')
        await key('Edit and resend')
        const edited = field('Message text')
        await edited.evaluate((node, end) => node.setSelectionRange(end, end), words.indexOf(' then'))
        await edited.press('Backspace')
        await edited.pressSequentially('this')
        assert.equal(await edited.inputValue(), words.replace('@export-report', 'this'))
        await key('Back to message')
        await key('Close message')

        // Pasted text never selects a name.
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
        await page.waitForURL(origin + '/skills')
        await text('Edit export-report').waitFor()
        space.role = 'member'
        await page.goto(origin + '/connections/skills')
        await page.waitForURL(origin + '/skills')
        await button(/^export-report, /).waitFor()
        assert.equal(await button('New skill').count(), 0)
        await act('More for export-report')
        assert.equal(await button('Edit export-report').count() + await button('Remove export-report').count(), 0)
        await button('Download export-report').waitFor()
        await key(/^export-report, /)
        await button('Download skill').waitFor()
        assert.equal(await field('Steps').count() + await button('Save skill').count(), 0)
        await capture('member-reading')

        bot.name = other.name + ' on the survey team'
        on.get(bot.id).delete(triage.id)
        await page.goto(conversation)
        await key('Bot menu for ' + bot.name)
        await button('Bot skills').waitFor()
        await capture('member-bot-menu')
        assert.equal(await button('Edit bot').count(), 0)
        await act('Bot skills')
        await button('export-report').waitFor()
        assert.equal(await button('triage-new-issues').count(), 0)
        assert.equal(await page.getByRole('switch').count(), 0)
        assert.equal(await button('Manage skills').count(), 0)
        await capture('member-bot-skills')
        await key('export-report')
        await button('Download skill').waitFor()
        on.get(bot.id).clear()
        await page.goto(origin + '/crew/' + bot.id + '/skills')
        await text('This bot has no skills yet.').waitFor()
        await capture('member-bot-skills-empty')

        // Filtering moves a previously distant bot to the second row.
        peers = Array.from({ length: 30 }, (_, index) => ({
            ...other, id: randomUUID(), name: 'Sample ' + index, handle: 'sample-' + index,
        }))
        await page.goto(chat)
        await composer.fill('')
        await composer.pressSequentially('@sample ')
        await page.getByRole('option').nth(29).waitFor()
        await composer.press('1')
        await page.getByRole('option', { name: /Bot Sample 10, .*2 of 11/ }).waitFor()
        await composer.press('ArrowDown')
        await page.waitForFunction(() => {
            const list = document.querySelector('[role=listbox]')?.getBoundingClientRect()
            const row = document.querySelector('[role=option][aria-selected=true]')?.getBoundingClientRect()
            return list && row && list.top <= row.top && row.bottom <= list.bottom
        })
        await composer.press('Tab')
        assert.equal(await composer.inputValue(), '@Sample 10 ')

        // Pasting the very same characters over a selection still replaces the mark.
        await composer.pressSequentially('please')
        await composer.evaluate(node => node.setSelectionRange(0, '@Sample 10'.length))
        await composer.evaluate(() => document.execCommand('insertText', false, '@Sample 10'))
        await composer.press('End')
        await composer.pressSequentially(' check')
        refuse = 'The message could not be sent.'
        await act('Send')
        await page.getByText(refuse).waitFor()
        assert.equal(last().body.text, '@Sample 10 please check')
        assert.deepEqual(last().body.references ?? [], [])

        // The roster may change in another session between two picks.
        peers[10].status = 'paused'
        peers[1].status = 'removed'
        await composer.fill('')
        await composer.pressSequentially('@sample 1')
        await page.getByRole('option', { name: /Bot Sample 11, .*1 of 9/ }).waitFor()
        assert.equal(await options.count(), 9)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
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
