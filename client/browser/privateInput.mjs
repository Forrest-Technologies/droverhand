// Offline proof of the shared client. Run after npm run browser.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import sample from '../../contracts/openapi/private-input.json' with { type: 'json' }
import { client, shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const origin = 'https://sample.example.test'
const policy = await contentSecurityPolicy()
const shots = process.env.DROVER_PRIVATE_SHOTS
const space = { id: randomUUID(), name: 'Sample team', slug: 'sample', role: 'owner', kind: 'team' }
const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
const bot = { id: sample.card.botId, name: 'Sample builder', handle: 'builder', status: 'active', model: 'sample' }
const { runId, requestId } = sample.card
const thread = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, activeRunId: runId,
    lastActivityAt: new Date().toISOString() }
const chat = '/api/spaces/' + space.id + '/threads/' + thread.id
const inputs = chat + '/private-inputs'
const detail = inputs + '/' + requestId
const message = { id: randomUUID(), threadId: thread.id, role: 'user', createdAt: thread.lastActivityAt,
    runId, position: 1, authorUserId: user.userId, runPrincipalUserId: user.userId,
    parts: [{ kind: 'text', text: 'Check the latest build for the sample repository.' }] }

// Keep both SSE streams open so the test controls exactly when a second device changes the card.
function streams() {
    const send = window.fetch.bind(window)
    window.fetch = async (url, init) => {
        const path = new URL(url, location.href).pathname
        if (!path.endsWith('/events') && !path.endsWith('/stream')) return send(url, init)
        const key = path.endsWith('/events') ? 'runFrame' : 'signal'
        const stream = new ReadableStream({ start(controller) {
            window[key] = value => value ? controller.enqueue(new TextEncoder().encode(
                'data: ' + JSON.stringify(value) + '\n\n')) : controller.close()
        } })
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } })
    }
}

async function exercise(browser, width, mode) {
    const options = { viewport: { width, height: 800 }, hasTouch: width === 360,
        colorScheme: mode, reducedMotion: 'reduce', serviceWorkers: 'block' }
    const page = await browser.newPage(options)
    page.setDefaultTimeout(10000)
    const token = randomUUID()
    const openCard = Promise.withResolvers()
    const errors = []
    let status = 'pending', approved = false, lost = false, refused = false, offline = false
    let submissions = 0, reads = 0, collections = 0, deadline, long = false
    const run = { id: runId, threadId: thread.id, botId: bot.id, rootRunId: runId, status: 'waiting',
        botName: bot.name, attempt: 1, started: 'message', waitingForCaller: true }
    const button = name => page.getByRole('button', { name, exact: true })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const field = page.getByLabel('GitHub token for this action only')
    const answer = page.getByLabel('Answer to share with the agent')
    const consent = page.getByRole('switch', { name: 'Share my answer with the agent' })
    const card = page.getByTestId('private-input')
    const signal = () => page.evaluate(threadId => window.signal({ kind: 'thread.changed', threadId }), thread.id)
    const frame = (seq, type, data) => page.evaluate(event => window.runFrame(event), { seq, runId, type, data })
    const capture = async (name, locator = card) => {
        if (!shots) return
        await locator.evaluate(async node => {
            node.scrollIntoView({ block: 'center' })
            node.style.outline = '3px solid #e68529'
            node.style.outlineOffset = '4px'
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
        })
        await page.screenshot({ path: join(shots, [name, width, mode].join('-') + '.png') })
        await locator.evaluate(node => { node.style.outline = ''; node.style.outlineOffset = '' })
    }
    const clean = async () => {
        assert.ok(!await page.evaluate(value =>
            [location.href, document.body.innerText, JSON.stringify(localStorage), JSON.stringify(sessionStorage),
                document.querySelector('[data-testid=chat-composer]')?.value ?? ''].some(text => text.includes(value)), token))
        assert.ok(!errors.length)
    }
    page.on('pageerror', () => errors.push('page error'))
    page.on('console', event => { if (event.text().includes(token)) errors.push('console') })
    await page.addInitScript(streams)
    const intercept = async route => {
        const req = route.request()
        const url = new URL(req.url())
        assert.equal(url.origin, origin)
        const path = url.pathname
        if (req.url().includes(token) || (path !== detail + '/submit' && req.postData()?.includes(token))) errors.push('request')
        if (req.isNavigationRequest() || shellFiles.includes(path.slice(1))) return route.fulfill({
            path: join(client, 'dist/browser', req.isNavigationRequest() ? 'index.html' : path.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === '/api/session') return reply(user)
        if (path === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (path.endsWith('/appearance')) return reply({ themeId: 'front-office', mode, accent: 'theme' })
        if (path.endsWith('/bots')) return reply([bot])
        if (path.endsWith('/threads')) return reply([thread])
        if (path === chat || path.endsWith('/main-thread')) return reply(thread)
        if (path === chat + '/messages/page') return reply({ messages: [message], hasEarlier: false })
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path.endsWith('/dreams')) return reply({ dreams: [] })
        if (path.endsWith('/skill-proposals')) return reply({ proposals: [] })
        if (path.endsWith('/tool-calls/' + requestId + '/decision')) {
            assert.deepEqual(req.postDataJSON(), { approved: true })
            approved = true
            await frame(4, 'tool.approved', { toolCallId: requestId })
            return reply({ ...run, statusReason: 'awaiting_input' })
        }
        if (path.endsWith('/runs')) return reply({ runs: [run] })
        if (path.endsWith('/runs/waiting')) return reply({ calls: approved ? [] : [{
            ...run, id: requestId, runId, toolName: sample.tool, kind: 'approval', toolTitle: 'Request private input',
        }] })
        if (path.endsWith('/runs/' + runId)) return reply({
            ...run, statusReason: approved ? 'awaiting_input' : 'awaiting_approval', lastEventSeq: 4,
        })
        if (path.endsWith('/runs/' + runId + '/usage')) return reply({
            currency: 'USD', own: { inputTokens: 0, outputTokens: 0 },
        })
        if (path === inputs) {
            collections++
            return reply(approved ? [requestId] : [])
        }
        if (path === detail) {
            reads++
            if (refused || !approved) return reply({}, 404)
            if (offline) return route.abort()
            await openCard.promise
            const expiresAt = ['submitted', 'pending', 'consuming'].includes(status) ?
                deadline ?? new Date(Date.now() + 300000).toISOString() : null
            return reply({ ...sample.card, status, expiresAt, fields: status === 'pending' ? sample.card.fields : [],
                reason: long ? 'Sample [reason](https://sample.example.test) ' + 'test'.repeat(85) : sample.card.reason })
        }
        if (path === detail + '/submit') {
            submissions++
            const body = req.postDataJSON()
            assert.ok(body.githubToken === token)
            delete body.githubToken
            assert.deepEqual(body, sample.submissionBeforeAddingToken)
            status = 'submitted'
            if (lost) { offline = true; return route.abort() }
            return reply({ status, expiresAt: new Date(Date.now() + 300000).toISOString() })
        }
        if (path === detail + '/revoke' || path === detail + '/decline') {
            assert.equal(req.postData(), null)
            status = path.endsWith('/revoke') ? 'revoked' : 'declined'
            return reply({ status, expiresAt: null })
        }
        return reply([])
    }
    await page.route('**/*', intercept)
    try {
        await page.goto(origin + '/chats/' + thread.id)
        await page.waitForFunction(() => window.runFrame && window.signal)
        await frame(1, 'tool.requested', { toolCallId: requestId, toolName: sample.tool,
            arguments: JSON.stringify(sample.arguments), title: 'Request private input', effect: 'ask' })
        await frame(2, 'tool.approval_requested', { toolCallId: requestId })
        await frame(3, 'run.waiting', { status: 'waiting' })
        await button('Approve once').waitFor()
        assert.equal(await field.count(), 0)
        if (width === 1280) {
            await act('Runs')
            await act('Waiting for me')
            await page.getByRole('button', { name: /Sample builder, Approval/ }).click()
            const guidance = page.getByText(/Open the chat to review this private request/)
            await guidance.waitFor()
            await capture('waiting', guidance)
            await act('Back to waiting')
            await act('Close runs')
        }
        await capture('approval', page.getByText(/Approval opens a private form/))
        await act('Approve once')
        await card.getByText('Checking request…').waitFor()
        assert.equal(await field.count(), 0)
        await capture('loading')
        openCard.resolve()
        await field.waitFor()
        assert.equal(await field.getAttribute('type'), 'password')
        assert.equal(await field.getAttribute('autocomplete'), 'off')
        assert.ok((await card.ariaSnapshot()).includes('Share my answer with the agent'))
        await page.setViewportSize({ width, height: width === 360 ? 1390 : 1190 })
        await capture('request')
        await act('Send input')
        await page.getByRole('alert').getByText(/Enter an answer/).waitFor()
        await capture('validation', page.getByRole('alert'))
        assert.equal(submissions, 0)
        await page.setViewportSize({ width, height: 800 })
        await answer.fill('Release')
        await field.fill(token)
        await act('Send input')
        await page.getByRole('alert').getByText(/Choose whether/).waitFor()
        assert.equal(submissions, 0)
        await act('Dismiss')
        await capture('dismissed')
        await act('Review private request')
        assert.ok(!(await field.inputValue()) && !(await answer.inputValue()))
        await field.fill(token)
        const visibility = state => page.evaluate(value => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, value })
            document.dispatchEvent(new Event('visibilitychange'))
        }, state)
        await visibility('hidden')
        await field.waitFor({ state: 'detached' })
        await visibility('visible')
        await field.waitFor()
        assert.ok(!(await field.inputValue()))
        await field.fill(token)
        await page.evaluate(() => window.dispatchEvent(new Event('pagehide')))
        await field.waitFor({ state: 'detached' })
        await page.evaluate(() => window.dispatchEvent(new Event('pageshow')))
        await field.waitFor()
        assert.ok(!(await field.inputValue()))
        const submit = async () => {
            await answer.fill('Release')
            await field.fill(token)
            await clean()
            if (width === 360) await consent.tap()
            else await consent.press('Space')
            await act('5 minutes')
            await button('Send input').evaluate(node => { node.click(); node.click() })
        }
        await submit()
        await button('Revoke').waitFor()
        assert.equal(submissions, 1)
        assert.equal(await field.count(), 0)
        await capture('submitted')
        await act('Revoke')
        await card.getByText('Input revoked.').waitFor()
        await capture('revoked')
        status = 'pending'
        await signal()
        await field.waitFor()
        lost = true
        await submit()
        await button('Check status').waitFor()
        assert.equal(await field.count(), 0)
        await capture('offline')
        offline = false
        await act('Check status')
        await button('Revoke').waitFor()
        assert.equal(submissions, 2)
        // A separate browser context receives only the wait, without a tool event or local draft.
        const before = collections
        const fresh = await browser.newPage(options)
        try {
            await fresh.addInitScript(streams)
            await fresh.route('**/*', intercept)
            await fresh.goto(origin + '/chats/' + thread.id)
            await fresh.waitForFunction(() => window.runFrame && window.signal)
            await fresh.evaluate(id => window.runFrame({
                runId: id, seq: 1, type: 'run.waiting', data: { status: 'waiting' },
            }), runId)
            await fresh.getByRole('button', { name: 'Revoke', exact: true }).waitFor()
            assert.ok(collections > before)
            assert.equal(await fresh.getByLabel('GitHub token for this action only').count(), 0)
            assert.equal(await fresh.getByText('Working…', { exact: true }).count(), 0)
        } finally {
            await fresh.close()
        }
        if (width === 1280) {
            await act('Runs')
            await page.getByRole('button', { name: /Sample builder, Needs you/ }).click()
            const guidance = page.getByText('Open the chat to review the private request.')
            await guidance.waitFor()
            await capture('run', guidance)
            await act('Back from run')
            await act('Close runs')
        }
        assert.equal(submissions, 2)
        for (const [state, words] of [['consuming', /claimed/], ['used', /consumed/], ['unavailable', /failed/],
            ['cancelled', /cancelled/], ['expired', /expired/], ['unknown', /closed/]]) {
            status = state
            await signal()
            await card.getByText(words).waitFor()
            assert.equal(await field.count(), 0)
            await capture(state)
        }
        status = 'pending'
        long = true
        await signal()
        await field.waitFor()
        assert.equal(await card.getByRole('link').count(), 0)
        assert.ok(await card.evaluate(node => node.scrollWidth <= node.clientWidth + 1 && document.body.scrollWidth <= innerWidth))
        await act('Decline')
        await card.getByText(/Request declined/).waitFor()
        await capture('declined')
        status = 'pending'
        long = false
        deadline = new Date(Date.now() + 1600).toISOString()
        await signal()
        await field.fill(token)
        await card.getByText(/expired/).waitFor()
        await field.waitFor({ state: 'detached' })
        refused = true
        await signal()
        await card.waitFor({ state: 'detached' })
        assert.equal(submissions, 2)
        assert.ok(reads > 0)
        await clean()
        console.log('Private input passed', width, mode)
    } finally {
        openCard.resolve()
        await page.close()
    }
}

const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280]) for (const mode of ['dark', 'light']) await exercise(browser, width, mode)
} finally {
    await browser.close()
}
