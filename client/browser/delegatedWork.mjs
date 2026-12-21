// Run after npm run browser with node browser/delegatedWork.mjs [screenshot-directory].
// Intercept the entire sample origin, including the signed-in session and parent event stream.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { client, shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'
import { delegatedWatchRefreshMs } from '../src/delegatedWatch.ts'

const origin = 'https://sample.test'
const policy = await contentSecurityPolicy()
if (import.meta.main) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath() })
    try {
        await checkDelegatedWork(browser, join(client, 'dist/browser'), process.argv[2])
    } finally {
        await browser.close()
    }
}

export async function checkDelegatedWork(browser, out, screenshots) {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const page = await browser.newPage({
                viewport: { width, height: 800 }, colorScheme, hasTouch: true, serviceWorkers: 'block',
                reducedMotion: colorScheme === 'light' ? 'reduce' : 'no-preference',
            })
            try {
                await exercise(page, width, colorScheme, out, screenshots)
                console.log('Delegated work passed', width, colorScheme)
            } catch (error) {
                console.error(width, colorScheme, await page.locator('body').innerText())
                throw error
            } finally {
                await page.close()
            }
        }
    }
}

async function exercise(page, width, mode, out, screenshots) {
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const space = randomUUID(), user = randomUUID(), run = randomUUID(), childRun = randomUUID(), call = randomUUID()
    const planner = { id: randomUUID(), name: 'Sample planner', handle: 'planner', model: 'sample', status: 'ready' }
    const helper = { ...planner, id: randomUUID(), name: 'Sample reviewer', handle: 'reviewer' }
    const createdAt = '2026-12-20T12:00:00Z'
    const main = { id: randomUUID(), botId: planner.id, isMain: true, isShared: false, lastActivityAt: createdAt }
    const child = { ...main, id: randomUUID(), botId: helper.id, isMain: false }
    const row = (thread, role, parts, position) => ({
        id: randomUUID(), threadId: thread.id, runId: thread === main ? run : childRun,
        runPrincipalUserId: user, createdAt, role, parts, position,
    })
    const note = (text, position) => row(child, 'assistant', [{ kind: 'text', text }], position)
    const task = 'Check the sample budget for missing totals.'
    const args = JSON.stringify({ bot_id: helper.id, task })
    const request = { toolCallId: call, toolName: 'delegate', arguments: args }
    const parent = [
        row(main, 'user', [{ kind: 'text', text: 'Review this sample expense report. '.repeat(96) }], 1),
        row(main, 'assistant', [{ kind: 'tool_call', ...request }], 2),
    ]
    const event = (type, data, seq) => ({ type, runId: run, seq, data: JSON.stringify(data) })
    const events = [event('tool.requested', request, 1), event('delegation.started', {
        toolCallId: call, childThreadId: child.id, childRunId: childRun, childBotId: helper.id,
    }, 2)]
    const root = '/api/spaces/' + space
    const source = root + '/threads/' + main.id
    const dest = root + '/threads/' + child.id
    const start = Promise.withResolvers(), finish = Promise.withResolvers()
    const terminal = mode === 'dark' ? 'completed' : width === 360 ? 'cancelled' : 'failed'
    const archived = row(child, 'user', [{ kind: 'text', text: task }], 1)
    const review = note('Checking sample receipts. ' + 'R'.repeat(124), 2)
    const question = randomUUID()
    const rows = [review, { ...note('Withheld sample', 3), withheld: true },
        row(child, 'assistant', [{ kind: 'tool_call', toolCallId: question, toolName: 'conversation_show' }], 4),
        row(child, 'tool', [{ kind: 'tool_result', toolCallId: question, isError: false,
            result: JSON.stringify({ kind: 'replies', title: 'Include sample receipts?', replies: ['Include them', 'Skip them'] }) }], 5)]
    let reads = 0
    let status = 200
    let gate = start
    let active = true
    await page.route('**/*', async route => {
        const req = route.request()
        const url = new URL(req.url())
        const path = url.pathname
        const reply = (json, status = 200) => route.fulfill({ json, status })
        assert.equal(url.origin, origin)
        if (!path.startsWith('/api/')) {
            const file = path === '/' ? 'index.html' : path.slice(1)
            assert.ok(shellFiles.includes(file))
            return route.fulfill({ path: join(out, file), headers: { 'Content-Security-Policy': policy } })
        }
        if (path === '/api/session') return reply({
            userId: user, email: 'sample@example.test', displayName: 'Sample', sessionOnly: false,
            spaces: [{ id: space, kind: 'team', name: 'Sample space', slug: 'sample', role: 'owner' }],
        })
        if (path === '/api/account/appearance')
            return reply({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        if (path === '/api/antiforgery')
            return route.fulfill({ status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/' } })
        if (path === root + '/bots') return reply([planner, helper])
        if (path === root + '/threads') return reply([main])
        if (path.endsWith('/main-thread') || path === source) return reply({ ...main, activeRunId: active ? run : null })
        if (path === root + '/themes') return reply([])
        if (path.endsWith('/models')) return reply({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path.endsWith('/stream')) return route.fulfill({ contentType: 'text/event-stream', body: ': sample\n\n' })
        if (path === source + '/messages/page') return reply({ messages: parent, hasEarlier: false })
        if (path === source + '/tool-events') return reply(events)
        if (path === root + '/runs/' + run + '/events') {
            await finish.promise
            return route.fulfill({ contentType: 'text/event-stream', body: events.map(item =>
                'id: ' + item.seq + '\ndata: ' + JSON.stringify(item) + '\n\n').join('') })
        }
        if (path.startsWith(dest)) {
            assert.equal(req.method(), 'GET')
            if (path === dest) return reply(child)
            assert.equal(path, dest + '/messages/page')
            reads++
            if (url.searchParams.has('before')) {
                assert.equal(url.searchParams.get('before'), review.id)
                return reply({ messages: [archived] })
            }
            const snapshot = rows.slice()
            await gate.promise
            return status === 200 ? reply({ messages: snapshot, hasEarlier: !!snapshot.length })
                : reply({ title: 'Untrusted response' }, status)
        }
        return reply({}, 404)
    })

    const button = name => page.getByRole('button', { name, exact: true })
    const dialog = page.getByRole('dialog')
    const text = name => dialog.getByText(name, { exact: true })
    const history = dialog.getByLabel('Delegated work history')
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const alternate = name => width === 360 ? button(name).press('Space') : button(name).click()
    const fit = async label => {
        assert.ok(await dialog.evaluate(node => [...node.querySelectorAll('[role=button]')].every(item => {
            const box = item.getBoundingClientRect()
            return box.x >= -1 && box.right <= innerWidth + 1 && box.height >= 44
        })), label)
        assert.ok(await history.evaluate(node => node.scrollWidth <= node.clientWidth + 1), label)
        if (screenshots) await page.screenshot({ path: join(screenshots, width + '-' + mode + '-' + label + '.png') })
    }
    async function quiet() {
        const count = reads
        await page.waitForTimeout(delegatedWatchRefreshMs + 200)
        assert.equal(reads, count)
    }
    await page.goto(origin)
    if (width === 360) await page.getByRole('button', { name: /^Sample planner/ }).first().tap()
    const composer = page.getByTestId('chat-composer')
    await composer.fill('Keep the sample draft')
    await act('Show details for Asked Sample reviewer')
    const parentScroll = () => page.getByTestId('chat-history').evaluate(node => node.scrollTop)
    await button('Open delegated work').scrollIntoViewIfNeeded()
    const position = await parentScroll()
    assert.ok(position > 0)
    await alternate('Open delegated work')
    await text('Loading delegated work…').waitFor()
    await fit('loading')
    start.resolve()
    await text('Working').waitFor()
    await text(review.parts[0].text).waitFor()
    assert.equal(reads, 1)
    await fit('working')
    assert.equal(await text('Withheld sample').count(), 0)
    await text('Include sample receipts?').waitFor()
    await text('Include them Skip them').waitFor()
    assert.equal(await dialog.getByRole('textbox').count(), 0)
    assert.equal(await button('Send answer').count(), 0)
    assert.equal(await button('Choose Include them').count(), 0)
    const visibility = value => page.evaluate(state => {
        Object.defineProperty(document, 'visibilityState', { configurable: true, value: state })
        document.dispatchEvent(new Event('visibilitychange'))
    }, value)
    await visibility('hidden')
    await quiet()
    status = 503
    await visibility('visible')
    await text('Couldn’t open the work. Try again.').waitFor()
    assert.equal(await text(review.parts[0].text).count(), 1)
    await fit('offline')
    status = 200
    rows.push(note('Comparing each sample receipt to the ledger. '.repeat(65), 6), note('Subtotal checked.', 7))
    await text('Subtotal checked.').waitFor()
    await history.evaluate(node => { node.scrollTop = 0 })
    await button('Latest work').waitFor()
    await history.focus()
    rows.push(note('All sample receipts accounted for.', 8))
    await text('All sample receipts accounted for.').waitFor()
    assert.ok(await history.evaluate(node => document.activeElement === node && node.scrollTop === 0))
    await fit('reading')
    await act('Earlier work')
    await text(task).waitFor()
    await quiet()
    await alternate('Latest work')
    await text('All sample receipts accounted for.').waitFor()
    await page.waitForFunction(() => {
        const node = document.querySelector('[aria-label="Delegated work history"]')
        return node.scrollTop > 0 && node.scrollHeight - node.clientHeight - node.scrollTop <= 1
    })
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    await button('Open delegated work').evaluate(node => {
        if (document.activeElement !== node) throw Error('Lost focus on return')
    })
    await quiet()
    assert.equal(await parentScroll(), position)
    assert.equal(await composer.inputValue(), 'Keep the sample draft')
    await act('Open delegated work')
    await text('All sample receipts accounted for.').waitFor()
    status = 403
    await text('This work is unavailable. Return to the conversation.').waitFor()
    assert.equal(await text('All sample receipts accounted for.').count(), 0)
    assert.equal(await text('Untrusted response').count(), 0)
    await quiet()
    status = 200
    rows.length = 0
    await alternate('Reload delegated work')
    await text('Waiting for the first message.').waitFor()
    await fit('empty')
    gate = Promise.withResolvers()
    const pending = gate
    const count = reads + 1
    await page.waitForRequest(req => req.url().includes(dest + '/messages/page'))
    await act('Reload delegated work')
    assert.equal(reads, count)
    await text('Refreshing…').waitFor()
    gate = start
    rows.push(note('Final sample review.', 9))
    active = false
    events.push(event('delegation.completed', { toolCallId: call, childRunId: childRun,
        childBotId: helper.id, outcome: terminal }, 3), event('run.completed', { status: 'completed' }, 4))
    parent.push(row(main, 'tool', [{ kind: 'tool_result', toolCallId: call,
        isError: terminal !== 'completed', result: JSON.stringify('Sample review ended.') }], 3))
    finish.resolve()
    await text('Final sample review.').waitFor()
    assert.equal(reads, count + 1)
    pending.resolve()
    await text(({ completed: 'Replied', failed: 'Failed', cancelled: 'Stopped' })[terminal]).waitFor()
    await quiet()
    await fit('terminal')
    assert.equal(await text('Final sample review.').count(), 1)
    await alternate('Close delegated work')
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(await composer.inputValue(), 'Keep the sample draft')
    assert.deepEqual(errors, [])
}
