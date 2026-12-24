// Exercise the shared setup screens against the loopback sample server, without a provider.
import { reloadScreen } from './playwright.mjs'
import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkFirstRun(browser, origin, { checkLayouts, checkTypingSpace }, sample) {
    const { sampleName, sampleEmail, sampleBot, password, setupCode } = sample
    const context = await browser.newContext({ viewport: { width: 360, height: 800 }, colorScheme: 'dark' })
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const field = (label) => page.getByLabel(label, { exact: true })
    const button = (name) => page.getByRole('button', { name, exact: true })
    const errors = []
    page.on('pageerror', (error) => errors.push(error))
    const connection = {
        id: randomUUID(), kind: 'openai_compatible', name: 'Sample connection '.repeat(8).trim(),
        status: 'ready', hasKey: true, defaultModel: 'sample-1844',
    }
    const model = {
        model: connection.defaultModel, displayName: 'Sample model', state: 'available',
        capabilities: {}, lastSeenAt: '2026-12-19T11:00:00Z',
    }
    const apiKey = randomUUID()
    const kinds = JSON.parse(readFileSync(new URL('../../backend/drover/catalog/kinds.json', import.meta.url)))
    const attemptId = randomUUID()
    let cancelled = false
    let connected = false
    let bot
    let creates = 0
    let opens = 0
    await page.route('**/api/**', async (route) => {
        const req = route.request()
        const url = new URL(req.url())
        assert.equal(url.origin, origin)
        const path = url.pathname.replace(/^\/api\/spaces\/[^/]+/, '')
        const reply = (json, status = 200) => route.fulfill({ status, json })
        if (path === '/api/model-provider-kinds')
            return reply(kinds)
        if (path === '/model-connections/sign-in') {
            assert.equal(req.postDataJSON().kind, 'copilot_signin')
            return reply({ attemptId, address: 'https://example.invalid/device', code: randomUUID(), wait: 'poll' })
        }
        if (path === '/model-connections/sign-in/' + attemptId) {
            if (req.method() === 'GET') return reply({ status: 'waiting' })
            assert.equal(req.method(), 'DELETE')
            cancelled = true
            return route.fulfill({ status: 204 })
        }
        if (path === '/model-connections') {
            if (req.method() === 'GET') return reply(connected ? [connection] : [])
            assert.equal(req.postDataJSON().kind, 'openai_compatible')
            assert.equal(req.postDataJSON().baseUrl, 'https://api.groq.com/openai/v1')
            assert.ok(req.postDataJSON().apiKey === apiKey)
            connected = true
            return reply({ ...connection, status: 'connected' }, 201)
        }
        if (path === `/model-connections/${connection.id}/test`)
            return reply({ succeeded: true, message: 'Sample connection passed.', connection })
        if (path === `/model-connections/${connection.id}/models`) return reply([model])
        if (path === '/bot-defaults')
            return reply({ defaults: { memoryChangeable: true, memoryEnabled: false, sandboxChangeable: true } })
        if (path === '/bots' && req.method() === 'POST') {
            creates++
            const body = req.postDataJSON()
            assert.equal(body.name, sampleBot)
            assert.equal(body.modelConnectionId, connection.id)
            assert.equal(body.model, model.model)
            assert.equal(body.parentBotId, null)
            assert.ok(body.instructions.startsWith(`You are ${sampleBot}, the lead`))
            bot = { ...body, id: 'bot-sample-1844', handle: 'sample-bot-1844', status: 'active' }
            return reply(bot, 201)
        }
        if (!bot && (path === '/bots' || path === '/threads')) return reply([])
        if (bot && path === `/bots/${bot.id}/definition`) return reply({
            ...bot, avatar: {}, descriptionForBots: '', depth: 0, runLimits: {}, buildLimits: {},
            modelSettings: { webSearch: 'off' }, memorySettings: { compaction: 'summarization' },
            sandboxPolicy: 'none', sandboxSettings: { network: 'off', allowedHosts: [] }, sandboxSharedWith: [],
        })
        if (bot && path === `/bots/${bot.id}/main-thread` && ++opens === 1) return reply({}, 503)
        return route.continue()
    })

    // A failed status check must leave sign-in available. Setup can close between GET and POST.
    await page.route('**/api/setup', (route) => route.fulfill({ status: 503, json: {} }), { times: 1 })
    await page.goto(origin)
    await button('Sign in').waitFor()
    await page.getByRole('alert').getByText(/check this server/).waitFor()
    await page.route('**/api/setup', (route) => route.fulfill({ json: { requiresCode: false } }), { times: 1 })
    await button('Check server setup').press('Enter')
    await field('Display name').fill(sampleName)
    assert.equal(await field('Setup code').count(), 0)
    await field('Email address').fill(sampleEmail)
    await field('Password').fill(password)
    await page.route('**/api/setup', (route) => {
        assert.equal(route.request().postDataJSON().setupCode, null)
        return route.fulfill({ status: 404, json: {} })
    }, { times: 1 })
    await button('Create account').click()
    await button('Sign in').waitFor()
    await page.getByRole('alert').getByText(/already set up/).waitFor()
    assert.equal(await field('Password').inputValue(), '')

    await page.goto(origin + '/setup')
    await field('Display name').waitFor()
    await checkLayouts(page, field('Display name'))
    await button('Sign in instead').press('Enter')
    await button('Check server setup').click()
    await field('Display name').fill('  ' + sampleName + '  ')
    await field('Email address').fill(' ' + sampleEmail + ' ')
    assert.equal(await field('Server address').count(), 0)
    await field('Setup code').fill(randomUUID())
    await field('Password').fill(password)
    await checkTypingSpace(page, field('Password'), button('Create account'), 375)
    await field('Password').press('Enter')
    await page.getByRole('alert').waitFor()
    for (const label of ['Password', 'Setup code']) {
        assert.equal(await field(label).inputValue(), '')
        assert.equal(await field(label).getAttribute('type'), 'password')
    }
    await checkLayouts(page, field('Setup code'))
    await field('Setup code').fill(setupCode)
    await field('Password').fill(password)
    await checkTypingSpace(page, field('Password'), button('Create account'), 240)
    const pending = Promise.withResolvers()
    await page.route('**/api/setup', async (route) => {
        await pending.promise
        await route.continue()
    }, { times: 1 })
    await button('Create account').click()
    await button('Creating account…').waitFor()
    assert.equal(await field('Password').inputValue(), '')
    assert.equal(await field('Setup code').inputValue(), '')
    pending.resolve()
    await page.setViewportSize({ width: 1280, height: 800 })
    await button('Maybe later').press('Enter')
    assert.equal(await page.evaluate(() => Notification.permission), 'default')
    await button('Finish later').press('Enter')
    await button('Set up your first bot').click()
    await button('Connect a model').press('Enter')
    const search = field('Search providers')
    await search.waitFor()
    await checkLayouts(page, search)
    await search.fill('missing-provider')
    await page.getByText('No matching providers.').waitFor()
    await search.fill('copilot')
    await button('Sign in to GitHub Copilot').press('Enter')
    await button('Start sign-in').click()
    await button('Cancel sign-in').press('Enter')
    await search.waitFor()
    assert.ok(cancelled)
    await search.fill('Alibaba')
    await button('Alibaba').click()
    await field('Workspace ID').fill('sample')
    await page.getByText('https://sample.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1').waitFor()
    await field('API key').fill(randomUUID())
    await field('Workspace ID').fill('changed')
    assert.equal(await field('API key').inputValue(), '')
    await button('Change provider').click()
    await search.fill('Ollama')
    await button('Ollama').click()
    assert.equal(await field('API key').count(), 0)
    await button('Change provider').press('Enter')
    await search.fill('groq')
    await button('Groq').press('Enter')
    await checkLayouts(page, field('Connection name'))
    assert.equal(await field('API key').inputValue(), '')
    await field('Connection name').fill(connection.name)
    await field('API key').fill(apiKey)
    await field('Default model ID (optional)').fill(model.model)
    await button('Save and test').click()
    await button('Use this connection').press('Enter')
    await field('Bot name').fill('Sample '.repeat(25))
    await checkLayouts(page, field('Bot name'))
    await button(new RegExp('^Model, ' + model.displayName)).waitFor()
    await page.setViewportSize({ width: 360, height: 800 })
    await field('Bot name').fill(sampleBot)
    await button(new RegExp('^Model, ' + model.displayName)).click()
    await field('Search models').fill(model.displayName)
    await button(new RegExp('^' + model.displayName)).click()
    await button('Create bot').press('Enter')
    await button('Open chat').waitFor()
    await button('Open chat').click()
    const composer = field(`Message ${sampleBot}`)
    await composer.waitFor()
    await checkLayouts(page, composer)
    assert.equal(creates, 1)
    assert.equal(opens, 2)
    const stored = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))
    for (const secret of [setupCode, password, apiKey]) assert.ok(!stored.includes(secret))
    // A restored member in an empty space cannot manage connections or create a bot.
    bot = undefined
    await page.route('**/api/session', async (route) => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = 'member'
        await route.fulfill({ json: session })
    })
    await reloadScreen(page, origin, '/chats')
    await page.getByText('No bots in this space.').waitFor()
    assert.equal(await button('Set up your first bot').count(), 0)
    assert.equal(await button('Connect a model').count(), 0)
    assert.deepEqual(errors, [])
    await context.close()
}
