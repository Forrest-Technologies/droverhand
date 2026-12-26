// Opt-in, sample-only proof using the browser runner's signed-in loopback session.
import { reloadScreen, openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkInitiativeRoutines(browser, origin, storageState) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                storageState,
                colorScheme,
                viewport: { width, height: 800 },
                timezoneId: 'UTC',
            })
            const page = await context.newPage()
            try {
                await check(page, origin, width)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, origin, width) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => (width === 360 ? button(name).click() : button(name).press('Enter'))
    const alternate = name => (width === 360 ? button(name).press('Space') : button(name).click())
    const field = label => page.getByLabel(label, { exact: true })
    async function fit(words) {
        await page.getByText(words, { exact: true }).first().waitFor()
        assert.ok(
            await page.evaluate(() => {
                const root = document.querySelector('[role=dialog]') ?? document.body
                return (
                    root.scrollWidth <= innerWidth &&
                    [...root.querySelectorAll('[role=button],[role=switch],input,textarea')].every(node => {
                        const box = node.getBoundingClientRect()
                        return !box.width || (box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
                    })
                )
            }),
            'Controls must fit at ' + width + ' for ' + words,
        )
    }
    const bot = {
        id: randomUUID(),
        name: 'Sample Scout',
        handle: 'sample-scout',
        status: 'active',
        instructions: 'Review trail conditions.',
        descriptionForBots: 'Checks trail reports',
        modelConnectionId: randomUUID(),
        model: 'sample-planner',
        avatar: { liveFace: false },
        modelSettings: { webSearch: 'off' },
        memorySettings: { compaction: 'summarization' },
        sandboxPolicy: 'none',
        sandboxSettings: { network: 'off', allowedHosts: [] },
        sandboxSharedWith: [],
        depth: 0,
        buildLimits: {},
        runLimits: { maxSteps: 20 },
    }
    const feed = { toolId: randomUUID(), selected: true, name: '', connection: '' }
    const settings = {
        lead: { botId: randomUUID(), name: 'Sample planner with a long name that has to wrap' },
        level: 'suggest',
        sources: ['notes', 'conversations'],
        quietHours: { start: '21:00', end: '07:00', timeZone: 'UTC' },
        briefTime: '08:00',
        dailyBudget: { cost: 1.25, tokens: null },
        actAfterUntrusted: 'ask',
        mutedTopics: [],
        kinds: { morningBrief: true, headsUp: true, readyDraft: true },
        dreamApply: 'review',
        plan: [],
        changeFeeds: [feed],
        botAllowed: true,
        deploymentAllowed: true,
        budgetSpent: true,
        budgetResetsAt: '2027-01-05T00:00:00Z',
        spend: { cost: 1.25, currency: 'USD', inputTokens: 1000, outputTokens: 200, hasUnpricedCalls: false },
    }
    const routine = {
        id: randomUUID(),
        ownerUserId: randomUUID(),
        botId: bot.id,
        prompt: 'Sample trail report',
        enabled: true,
        cron: '0 8 * * 1-5',
        timeZone: 'UTC',
        threadMode: 'same_thread',
        trigger: 'time',
        nextRunAt: '2027-01-04T08:00:00Z',
    }
    const other = {
        ...routine,
        id: randomUUID(),
        enabled: false,
        nextRunAt: null,
        prompt: 'Sample-' + 'report'.repeat(26),
    }
    const writes = []
    const loading = Promise.withResolvers()
    const more = Promise.withResolvers()
    let empty = false
    let role = 'owner',
        reads = 0,
        pages = 0,
        spaceReads = 0
    const space = '/api/spaces/space-sample-1844'
    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = role
        await route.fulfill({ json: session })
    })
    await page.route('**/api/time-zones', route => route.fulfill({ json: [{ id: 'UTC', offsetMinutes: 0 }] }))
    await page.route('**' + space + '/**', async route => {
        const request = route.request()
        const url = new URL(request.url())
        const path = url.pathname.slice(space.length)
        const method = request.method()
        const reply = (json, status = 200) => route.fulfill({ json, status })
        const target = '/bots/' + bot.id
        if (path === '/bots') return reply([bot])
        if (path === '/threads') return reply([])
        if (path === target + '/side-chats') return reply({ chats: [] })
        if (path === '/model-connections')
            return reply([
                {
                    id: bot.modelConnectionId,
                    name: 'Sample connection',
                    status: 'ready',
                    kind: 'sample',
                    hasKey: false,
                },
            ])
        if (path === '/approvals')
            return reply({ level: 'ask', inForce: 'ask', locked: false, available: ['ask'] })
        if (path === '/bot-defaults')
            return reply({
                defaults: {
                    memoryEnabled: false,
                    memoryChangeable: true,
                    sandboxChangeable: true,
                    limitsChangeable: true,
                },
            })
        if (path.endsWith('/limits/options')) return reply({ maxSteps: 40 })
        if (path === target + '/definition') return reply(bot)
        if (path === target + '/schedules') return reply([routine])
        if (path === '/schedules/page') {
            spaceReads++
            if (!url.search) return reply({ schedules: [routine], next: routine.id })
            assert.equal(url.searchParams.get('after'), routine.id)
            if (!pages++) {
                await more.promise
                return reply({}, 503)
            }
            return reply({ schedules: [other], next: null })
        }
        if (path === '/schedules/mine') return reply(empty ? [] : [routine])
        if (path === '/schedules/mine/' + routine.id + '/turn-off' && method === 'POST') {
            writes.push(path)
            Object.assign(routine, { enabled: false, nextRunAt: null })
            return reply(routine)
        }
        if (path === '/me/initiative/lead' && method === 'PUT') {
            const chosen = request.postDataJSON()
            writes.push(chosen)
            settings.lead = { botId: chosen.botId, name: bot.name }
            return reply(settings)
        }
        if (path === '/me/initiative' && method === 'GET') {
            if (!reads++) {
                await loading.promise
                return reply({}, 503)
            }
            return reply(settings)
        }
        if (path === '/me/initiative/pause' && method === 'PUT') {
            writes.push(request.postDataJSON())
            settings.pausedUntil = writes.at(-1).paused ? '2099-01-01T00:00:00Z' : null
            return reply(settings)
        }
        if (path === '/me/initiative' && method === 'PUT') {
            const body = request.postDataJSON()
            writes.push(body)
            Object.assign(settings, body, { changeFeeds: body.changeFeeds.length ? [feed] : [] })
            return reply(settings)
        }
        if (path === '/me/plan' && method === 'GET') return reply(settings.plan)
        if (path === '/me/plan' && method === 'POST') {
            const item = {
                ...request.postDataJSON(),
                id: randomUUID(),
                source: 'person',
                updatedAt: '2026-12-20T10:00:00Z',
            }
            writes.push(item)
            settings.plan.push(item)
            return reply(item, 201)
        }
        if (path === '/me/plan/' + settings.plan[0]?.id) {
            if (method === 'DELETE') {
                writes.push(path)
                settings.plan.pop()
                return route.fulfill({ status: 204 })
            }
            assert.equal(method, 'PUT')
            const body = request.postDataJSON()
            writes.push(body)
            Object.assign(settings.plan[0], body)
            if (body.clearDue) settings.plan[0].due = null
            return reply(settings.plan[0])
        }
        return route.continue()
    })

    await page.goto(origin)
    await openMore(page)
    await act('Crew')
    await alternate('Initiative for Sample Scout')
    await fit('Loading initiative…')
    loading.resolve()
    await fit('Couldn’t load from the server. Try again.')
    await act('Try again')
    await fit('Daily limit: USD 1.25')
    await fit('Used today: USD 1.25')
    await fit(/^You’ve reached today’s limit\. Background work starts again .+\.$/)
    await alternate('Make Sample Scout my lead')
    await fit('Sample Scout is now your lead.')
    assert.equal(writes.shift().botId, bot.id)
    assert.equal(await button('Make Sample Scout my lead').count(), 0)
    await act('Pause for today')
    await alternate('Resume')
    await fit('Pause cleared.')
    assert.deepEqual(
        writes.map(change => change.paused),
        [true, false],
    )
    await act('Edit settings')
    await fit('Initiative level')
    await alternate('Daily limit, Tokens')
    await field('Tokens per day').fill('1200')
    await field('Start').fill('20:00')
    await field('Weekday brief time').fill('07:45')
    await field('Change feed, ' + feed.toolId).press('Space')
    await fit('Overnight changes to notes')
    await page.keyboard.press('Escape')
    await act('Keep editing')
    await alternate('Save settings')
    await fit('Remove change feeds?')
    await act('Cancel')
    assert.equal(writes.length, 2)
    await act('Save settings')
    await alternate('Remove and save')
    await fit('Settings saved.')
    assert.deepEqual(writes.at(-1).dailyBudget, { cost: null, tokens: 1200 })
    assert.equal(settings.quietHours.start, '20:00')
    assert.equal(settings.briefTime, '07:45')
    assert.deepEqual(settings.changeFeeds, [])
    await act('See the game plan')
    await fit('Add goals, deadlines or ideas you want your bots to track.')
    await alternate('Add entry')
    const long = 'Sample-' + 'trail'.repeat(25)
    await field('Plan entry').fill(long)
    await act('List, Upcoming')
    await field('Due date and time (optional)').fill('2027-01-01 09:00')
    await act('Save entry')
    await fit(long)
    assert.equal(settings.plan[0].due, '2027-01-01T09:00:00.000Z')
    await alternate('Edit ' + long)
    await field('Plan entry').fill('Sample update')
    settings.plan[0].text = 'Sample concurrent edit'
    await act('Save entry')
    await fit('This entry changed. Reload the plan before editing again.')
    assert.equal(writes.length, 4)
    await act('Discard and reload')
    await alternate('Discard draft')
    await act('Edit Sample concurrent edit')
    await field('Plan entry').fill('Sample update')
    await field('Due date and time (optional)').fill('')
    await alternate('Save entry')
    await fit('Entry saved.')
    assert.equal(writes.at(-1).clearDue, true)
    await act('Remove Sample update')
    await alternate('Cancel')
    assert.equal(writes.length, 5)
    await alternate('Remove Sample update')
    await act('Confirm removal')
    await fit('Entry removed.')
    settings.botAllowed = false
    await alternate('Reload game plan')
    await fit('Add goals, deadlines or ideas you want your bots to track.')
    await act('Back to initiative')
    await act('Reload initiative')
    await fit('Sample Scout has initiative turned off.')
    assert.equal(await button('Pause for today').count(), 0)
    await act('Close initiative')

    await act('Settings')
    await alternate('Routines')
    await fit('Loading more routines…')
    assert.equal(await button(/Show turned off/).count(), 0)
    more.resolve()
    await fit('Couldn’t load more routines. Check your connection.')
    await fit(routine.prompt)
    await act('Try again')
    await alternate('Show turned off (1)')
    await fit(other.prompt)
    assert.equal(spaceReads, 3)
    await act('Mine')
    await fit('Only routines that run as you are shown here.')
    await alternate('Open Sample Scout routine, ' + routine.prompt)
    await fit('Edit routine')
    role = 'member'
    await reloadScreen(page, origin, '/crew/' + bot.id)
    await act('Settings')
    await act('Routines')
    await fit(routine.prompt)
    assert.equal(await button('All routines').count(), 0)
    assert.equal(await button(/Open Sample Scout routine/).count(), 0)
    await act('Turn off ' + routine.prompt)
    await alternate('Cancel')
    assert.equal(routine.enabled, true)
    await alternate('Turn off ' + routine.prompt)
    await act('Confirm turn off')
    await fit('Routine turned off.')
    await act('Show turned off (1)')
    await fit(routine.prompt)
    assert.equal(routine.enabled, false)
    empty = true
    await alternate('Reload routines')
    await fit('No routines run as you.')
    assert.equal(spaceReads, 3)
    await act('Close routines')
    bot.status = 'paused'
    settings.botAllowed = true
    await openMore(page)
    await act('Crew')
    await page.getByText('paused', { exact: true }).waitFor()
    await alternate('Chat with Sample Scout')
    await button('Conversations').waitFor()
    await act('Initiative for Sample Scout')
    await fit('This bot is paused. If you have another bot, it becomes your lead.')
    await alternate('See the game plan')
    await fit('Add goals, deadlines or ideas you want your bots to track.')
    assert.deepEqual(errors, [])
}
