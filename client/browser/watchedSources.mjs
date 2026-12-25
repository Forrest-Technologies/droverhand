// Signed-in, loopback sample only. The message that the lead looks at the person's calendar and mail
// from now on, its buttons, and the same choice under Initiative.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

const words =
    "I'm now checking your calendar and mail for changes. In your calendar I look at today and the next 7 days. " +
    'In your mail I look at threads from the last 7 days, sent and received. I only keep the titles and times.'

export async function checkWatchedSources(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, viewport: { width, height: 800 },
            })
            try {
                await check(await context.newPage(), origin, width)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, origin, width) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string', disabled: false })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    async function fit(label) {
        await page.getByText(label, { exact: true }).first().waitFor()
        assert.ok(await page.evaluate(() => [...document.querySelectorAll('[role=button]')].every(item => {
            const box = item.getBoundingClientRect()
            return !box.width || !item.closest('[data-testid=chat-history],[role=dialog]') ||
                (box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
        })), label)
    }
    const createdAt = '2026-12-19T11:00:00Z'
    const bot = { id: randomUUID(), name: 'Sample planner', handle: 'sample-planner', status: 'active', model: 'sample' }
    const main = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, lastActivityAt: createdAt }
    const base = '/api/spaces/space-sample-1844'
    const root = base + '/threads/' + main.id
    const watched = [{ kind: 'calendar', on: true }, { kind: 'mail', on: true }]
    const said = { id: randomUUID(), role: 'assistant', createdAt, position: 1, parts: [{ kind: 'text', text: words }],
        outreach: { kind: 'heads_up', state: 'sent', feedback: null, draftThreadId: null, approval: null, watching: watched } }
    const settings = {
        lead: { botId: bot.id, name: bot.name },
        level: 'draft',
        sources: ['conversations', 'notes', 'tool_reads'],
        quietHours: { start: '21:00', end: '07:00', timeZone: 'Europe/Paris' },
        briefTime: '08:00',
        dailyBudget: { cost: 5, tokens: null },
        actAfterUntrusted: 'ask',
        mutedTopics: [],
        kinds: { morningBrief: true, headsUp: true, readyDraft: true },
        dreamApply: 'review',
        plan: [],
        changeFeeds: [],
        botAllowed: true,
        deploymentAllowed: true,
        budgetSpent: false,
        spend: { cost: 0, currency: 'USD', inputTokens: 0, outputTokens: 0, hasUnpricedCalls: false },
        watched,
    }
    let fail = true
    await page.route('**/api/time-zones', route => route.fulfill({ json: [{ id: 'Europe/Paris', offsetMinutes: 0 }] }))
    await page.route('**/api/spaces/*/**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === base + '/bots') return reply([bot])
        if (path === base + '/threads') return reply([main])
        if (path === root || path.endsWith('/main-thread')) return reply(main)
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path === root + '/messages/page') return reply({ messages: [said], hasEarlier: false })
        if (path === base + '/me/initiative') return reply(settings)
        if (path.startsWith(base + '/me/initiative/watched/')) {
            if (fail) {
                fail = false
                return reply({}, 503)
            }
            watched.find(source => path.endsWith('/' + source.kind)).on = request.postDataJSON().on
            return reply(settings)
        }
        return route.continue()
    })
    await page.goto(origin)
    await button(/^Sample planner/).first().click()
    await fit(words)
    assert.equal(await button('Useful').count(), 0)

    await alternate('Stop checking my mail')
    await fit('Couldn’t save your choice. Try again.')
    await act('Stop checking my mail')
    await fit('Your mail isn’t being checked.')
    await button('Stop checking my calendar').waitFor()
    await alternate('Check my mail again')
    await button('Stop checking my mail').waitFor()

    await page.goto(origin)
    await act('Crew')
    await act('Initiative for Sample planner')
    await fit('Checked for changes')
    const calendar = page.getByRole('switch', { name: 'Check my calendar', exact: true })
    assert.equal(await calendar.isChecked(), true)
    await calendar.press('Space')
    await fit('Your calendar isn’t checked anymore.')
    assert.equal(await calendar.isChecked(), false)
    assert.deepEqual(watched, [{ kind: 'calendar', on: false }, { kind: 'mail', on: true }])
    assert.deepEqual(errors, [])
}
