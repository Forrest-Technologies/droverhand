// Signed-in, loopback sample only. The lead's one message about itself: Settings, Turn off, and the
// time zone a device sends with a message and offers in the settings.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

const zone = 'America/New_York'
const words =
    "I'm your lead bot. I check your chats, notes and plan, and tell you when something needs your attention.\n\n" +
    "On weekdays at 08:00 I'll send a short brief if there's something to report.\n\n" +
    "I'll prepare drafts for you to check. I can only send or change things through tools you've already allowed.\n\n" +
    'This background work can cost up to USD 5.00 a day.'

export async function checkLeadIntroduction(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState, colorScheme, hasTouch: true, timezoneId: zone, viewport: { width, height: 800 },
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
    const card = { kind: 'heads_up', state: 'sent', feedback: null, draftThreadId: null, approval: null,
        introduction: { on: true } }
    const said = { id: randomUUID(), role: 'assistant', createdAt, position: 1,
        parts: [{ kind: 'text', text: words }], outreach: card }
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
    }
    const saves = []
    const zones = []
    let fail = true
    await page.route('**/api/time-zones', route => route.fulfill({ json:
        ['America/New_York', 'Europe/Paris'].map(id => ({ id, offsetMinutes: 0 })) }))
    await page.route('**/api/spaces/*/**', async route => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === base + '/bots') return reply([bot])
        if (path === base + '/threads') return reply([main])
        if (path === root || path.endsWith('/main-thread')) return reply(main)
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path === root + '/messages/page') return reply({ messages: [said], hasEarlier: false })
        if (path === root + '/messages') {
            zones.push(request.headers()['time-zone'])
            return reply({ title: 'Sample stop' }, 503)
        }
        if (path === base + '/me/initiative') {
            if (request.method() === 'GET') return reply(settings)
            if (fail) {
                fail = false
                return reply({}, 503)
            }
            saves.push(request.postDataJSON())
            Object.assign(settings, saves.at(-1), { changeFeeds: [] })
            return reply(settings)
        }
        return route.continue()
    })
    await page.goto(origin)
    await button(/^Sample planner/).first().click()
    await fit('This background work can cost up to USD 5.00 a day.')
    assert.equal(await button('Useful').count(), 0)

    await act('Settings for Sample planner')
    await fit('Quiet from 21:00 to 07:00 in Europe/Paris')
    await act('Edit settings')
    await fit('Use this device’s time zone (' + zone + ')')
    await alternate('Use this device’s time zone (' + zone + ')')
    assert.equal(await button(/^Use this device/).count(), 0)
    fail = false
    await act('Save settings')
    await fit('Quiet from 21:00 to 07:00 in ' + zone)
    assert.equal(saves.at(-1).quietHours.timeZone, zone)
    await act('Close initiative')

    fail = true
    await alternate('Turn off background work')
    await fit('Couldn’t turn off background work. Try again.')
    await act('Turn off background work')
    await fit('Background work is off.')
    assert.equal(saves.at(-1).level, 'off')
    assert.equal(saves.at(-1).quietHours.timeZone, zone)
    assert.equal(await button('Turn off background work').count(), 0)

    await page.getByTestId('chat-composer').fill('Sample question')
    await button('Send').click()
    for (let tries = 0; !zones.length && tries < 50; tries++) await page.waitForTimeout(50)
    assert.deepEqual([...new Set(zones)], [zone])
    assert.deepEqual(errors, [])
}
