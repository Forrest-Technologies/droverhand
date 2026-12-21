// After npm run browser, run node browser/routineDeliveries.mjs. All requests stay in the sample fixture.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { client } from './build.mjs'
import { chromiumPath, loadPlaywright } from './playwright.mjs'

export async function checkRoutineDeliveries(browser, out = resolve(client, 'dist/browser')) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const context = await browser.newContext({
                viewport: { width, height: 800 },
                colorScheme,
                timezoneId: 'UTC',
                serviceWorkers: 'block',
            })
            const page = await context.newPage()
            try {
                await check(page, width, colorScheme, out)
                console.log('Routine deliveries passed', width, colorScheme)
            } finally {
                await context.close()
            }
        }
    }
}

async function check(page, width, mode, out) {
    const origin = 'https://sample.invalid'
    async function capture(state) {
        if (process.env.DROVER_PROOF_DIR)
            await page.screenshot({
                path: resolve(process.env.DROVER_PROOF_DIR, `deliveries-${width}-${mode}-${state}.png`),
            })
    }
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', (error) => errors.push(error))
    const button = (name) => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = (name) => (width === 360 ? button(name).click() : button(name).press('Enter'))
    const alternate = (name) => (width === 360 ? button(name).press('Space') : button(name).click())
    const field = (label) => page.getByLabel(label, { exact: true })
    async function fit(words) {
        await page.getByText(words, { exact: true }).first().waitFor()
        assert.ok(
            await page.evaluate(() => {
                const root = document.querySelector('[role=dialog]') ?? document.body
                return (
                    root.scrollWidth <= innerWidth &&
                    [...root.querySelectorAll('[role=button],[role=switch],input,textarea')].every((node) => {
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
    const secret = randomUUID()
    const routine = {
        id: randomUUID(),
        ownerUserId: randomUUID(),
        botId: bot.id,
        prompt: 'Sample trail report',
        enabled: true,
        cron: '',
        timeZone: '',
        threadMode: 'same_thread',
        trigger: 'call',
        nextRunAt: null,
        acceptingCalls: true,
        callsStartedToday: 5,
        callsToday: 12,
        callSecret: secret,
        maxCallsPerDay: 5,
        eventFilter: { kinds: ['sample'] },
        callsADayCap: 5,
        callPath: '/api/calls/' + randomUUID(),
    }
    const space = '/api/spaces/' + randomUUID()
    const session = {
        userId: routine.ownerUserId,
        email: 'sample@example.invalid',
        displayName: 'Sample editor',
        sessionOnly: false,
        spaces: [
            { id: space.split('/').at(-1), kind: 'team', name: 'Sample crew', slug: 'sample', role: 'owner' },
        ],
    }
    const writes = []
    const runId = randomUUID()
    const log = ['started', 'rate_limited', 'filtered', 'capped', 'refused'].map((outcome, index) => ({
        id: randomUUID(),
        receivedAt: `2026-12-21T12:0${5 - index}:00.123456+00:00`,
        eventKind: index ? null : 'sample.event.'.repeat(30),
        deliveryId: index ? null : randomUUID().repeat(4),
        bodyBytes: 1096,
        outcome,
        reason: outcome === 'refused' ? 'Sample refusal. '.repeat(14) : null,
        runId: index ? null : runId,
        repeatCount: index ? 0 : 2,
        lastRepeatedAt: index ? null : '2026-12-21T12:09:00Z',
    }))
    const { id, receivedAt } = log.at(-1)
    const loading = Promise.withResolvers()
    const inbox = Promise.withResolvers()
    let first = 0,
        older = 0,
        mine = true,
        empty = false,
        denied = false,
        refuseSave = true
    await page.addInitScript(() => {
        Object.defineProperty(navigator, 'clipboard', {
            value: {
                writeText: async (value) => {
                    window.sampleCopy = value
                },
            },
        })
    })
    await page.route('**/*', async (route) => {
        const request = route.request()
        const url = new URL(request.url())
        assert.equal(url.origin, origin)
        if (!url.pathname.startsWith('/api/'))
            return route.fulfill({
                path: resolve(
                    out,
                    url.pathname === '/' ? 'index.html' : url.pathname.slice(1),
                ),
            })
        const path = url.pathname.replace(space, '')
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '/api/session') return reply(session)
        if (path === '/api/antiforgery')
            return route.fulfill({
                status: 204,
                headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/' },
            })
        if (path === '/api/account/appearance')
            return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        if (path === '/themes') return reply([])
        const target = '/bots/' + bot.id
        if (path === '/bots') return reply([bot])
        if (path === '/threads') {
            if (session.spaces[0].role === 'admin') await inbox.promise
            return reply([])
        }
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
        if (path === '/schedules/mine') return reply(mine ? [routine] : [])
        if (path === '/schedules/page') return reply({ schedules: [routine], next: null })
        if (path === target + '/schedules/options')
            return reply({ allowCalls: true, maxCallBodyBytes: 1000, maxCallsPerHour: 60, callsADayCap: 500 })
        const current = target + '/schedules/' + routine.id
        if (path === current + '/deliveries') {
            if (denied) return reply({}, 404)
            if (url.search) {
                assert.equal(url.searchParams.get('before'), receivedAt)
                assert.equal(url.searchParams.get('beforeId'), id)
                if (!older++) return reply({}, 503)
                return reply({
                    deliveries: [
                        { ...log[0], id: randomUUID(), receivedAt: '2026-12-19T12:00:00Z', runId: null },
                    ],
                    retentionDays: 7,
                    next: null,
                })
            }
            if (!first++) {
                await loading.promise
                return reply({}, 503)
            }
            return reply({
                deliveries: empty ? [] : log,
                retentionDays: 7,
                next: empty ? null : { id, receivedAt },
            })
        }
        if (path === '/runs/' + runId)
            return reply({
                id: runId,
                threadId: randomUUID(),
                botId: bot.id,
                rootRunId: runId,
                status: 'completed',
                attempt: 1,
            })
        if (path === '/runs/' + runId + '/usage')
            return reply({ currency: 'USD', own: { inputTokens: 1, outputTokens: 1 } })
        if (path.endsWith('/tool-events')) return reply([])
        if (
            request.method() === 'PUT' &&
            [current, current + '/accepting-calls', '/schedules/call-limit'].includes(path)
        ) {
            const body = request.postDataJSON()
            writes.push(body)
            if (path === '/schedules/call-limit') {
                if (refuseSave) {
                    refuseSave = false
                    return reply({}, 503)
                }
                return route.fulfill({ status: 204 })
            }
            if (path === current) {
                routine.maxCallsPerDay = body.clearMaxCallsPerDay ? null : body.maxCallsPerDay
                routine.callsADayCap = routine.maxCallsPerDay ?? 500
            } else routine.acceptingCalls = body.acceptingCalls
            return reply(routine)
        }
        return reply({}, 404)
    })
    async function open() {
        await page.goto(origin)
        // An editor can enter Settings before Chats has supplied the bot list.
        if (session.spaces[0].role !== 'admin') await page.waitForURL(origin + '/chats')
        await act('Settings')
        await alternate('Routines')
        await fit(routine.prompt)
    }
    const select = 'Open Sample Scout routine, ' + routine.prompt
    const toggle = page.getByRole('switch', { name: 'Accept calls' })
    await open()
    await alternate(select)
    await fit('Edit routine')
    await fit('5 of 5 calls today')
    await fit('Daily limit reached. Calls are ignored until midnight UTC.')
    assert.equal(first, 0)
    await capture('capped')
    await act('Delivery log')
    await fit('Loading the delivery log.')
    await capture('loading')
    loading.resolve()
    await fit('Couldn’t load the delivery log. Check your connection and try again.')
    await capture('failed')
    await alternate('Try again')
    await fit('Kept for 7 days.')
    await fit('Started')
    await fit('Rate limited')
    await fit('Filtered')
    await fit('Over the daily limit')
    await fit('Refused')
    await page.getByText(log.at(-1).reason.trim()).scrollIntoViewIfNeeded()
    await capture('long')
    await button(/More for the call/).click()
    await fit('Copy delivery ID')
    await act('Copy delivery ID')
    await fit('Delivery ID copied.')
    assert.equal(await page.evaluate(() => window.sampleCopy), log[0].deliveryId)
    assert.ok(!(await page.locator('body').innerText()).includes(secret))
    await button('Open run').scrollIntoViewIfNeeded()
    await capture('loaded')
    await page.evaluate(() => {
        navigator.clipboard.writeText = async () => {
            throw new Error('Unavailable')
        }
    })
    await alternate('Copy delivery ID')
    await fit('Select the delivery ID above and copy it manually.')
    await alternate('Open run')
    await fit('Run details')
    await fit('Completed')
    await act('Back from run')
    await act('Older calls')
    await fit('Couldn’t load the delivery log. Check your connection and try again.')
    await fit('Started')
    await alternate('Try again')
    await fit('Queued')
    assert.equal(await button('Open run').count(), 0)
    await act('Newer calls')
    await fit('Refused')
    denied = true
    await act('Refresh the delivery log')
    await fit('Delivery log unavailable. Check your access or reload the routine.')
    assert.equal(await button('Open run').count(), 0)
    denied = false
    empty = true
    await alternate('Try again')
    await fit('No calls in the last 7 days.')
    await capture('empty')
    await toggle.press('Space')
    await act('Cancel')
    assert.equal(writes.length, 0)
    await toggle.click()
    await alternate('Stop calls')
    await fit('Stopped')
    await button('Edit routine').waitFor()
    await capture('stopped')
    await toggle.press('Space')
    await act('Resume calls')
    await fit('Calls resumed.')
    assert.deepEqual(writes, [{ acceptingCalls: false }, { acceptingCalls: true }])
    await act('Edit routine')
    const limit = field('Calls a day')
    await limit.fill('0')
    assert.ok(await button('Review routine').isDisabled())
    await limit.fill('3')
    await act('Cancel edit')
    await alternate('Keep editing')
    assert.equal(await limit.inputValue(), '3')
    await act('Review routine')
    await fit('Save routine changes?')
    assert.match(await page.locator('body').innerText(), /limited to 3 a day/)
    await alternate('Save routine')
    await fit('5 of 3 calls today')
    assert.equal(writes.at(-1).maxCallsPerDay, 3)
    for (const key of ['eventFilter', 'callAuth', 'callSecret', 'callPath'])
        assert.ok(!(key in writes.at(-1)))
    await alternate('Edit routine')
    await limit.fill('')
    await alternate('Review routine')
    await act('Save routine')
    await fit('5 of 500 calls today')
    assert.equal(writes.at(-1).clearMaxCallsPerDay, true)
    session.spaces[0].role = 'admin'
    mine = false
    await open()
    await button(select).waitFor()
    inbox.resolve()
    await act('Set space call limit')
    await fit('Server limit — 500 calls a day')
    const spaceField = field('Calls a day per routine')
    await spaceField.fill('501')
    assert.ok(await button('Review space limit').isDisabled())
    await spaceField.fill('30')
    await capture('space')
    await page.keyboard.press('Escape')
    await alternate('Keep editing')
    assert.equal(await spaceField.inputValue(), '30')
    await act('Review space limit')
    await alternate('Cancel')
    assert.equal(await spaceField.inputValue(), '30')
    await alternate('Review space limit')
    await act('Save space limit')
    await fit('Couldn’t save the space limit. Check your access and connection, then try again.')
    await alternate('Save space limit')
    await fit('Space limit saved at 30 calls a day per routine.')
    assert.deepEqual(writes.at(-1), { maxCallsPerDay: 30 })
    await button(select).waitFor()
    await act('Set space call limit')
    await fit('Server limit — 500 calls a day')
    await act('Use server limit')
    await alternate('Reset space limit')
    await fit('Space now uses the server limit.')
    assert.deepEqual(writes.at(-1), { maxCallsPerDay: null })
    await alternate(select)
    await fit('Only the person who made this routine can edit it or turn it on.')
    assert.equal(await button('Edit routine').count(), 0)
    await toggle.click()
    await act('Stop calls')
    await fit('Stopped. Only the creator can resume calls.')
    assert.ok(await toggle.isDisabled())
    session.spaces[0].role = 'member'
    mine = true
    await open()
    assert.equal(await button('Set space call limit').count(), 0)
    assert.equal(await button(select).count(), 0)
    assert.equal(await toggle.count(), 0)
    assert.equal(await button('Delivery log').count(), 0)
    assert.deepEqual(errors, [])
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
    const browser = await (await loadPlaywright()).chromium.launch({ executablePath: await chromiumPath() })
    try {
        await checkRoutineDeliveries(browser)
    } finally {
        await browser.close()
    }
}
