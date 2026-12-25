// Run from client after npm run browser. A live choices card stays formatted and under the reply.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import http from 'node:http'
import { sampleShell } from './sampleShell.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const shell = await sampleShell('dist/browser')
const policy = await contentSecurityPolicy()
const userId = randomUUID()
const space = { id: randomUUID(), kind: 'team', name: 'Sample space', slug: 'sample', role: 'owner' }
const bot = { id: randomUUID(), name: 'Sample reviewer', handle: 'reviewer', status: 'ready', model: 'sample' }
const createdAt = '2026-12-25T12:00:00Z'
const thread = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, lastActivityAt: createdAt }
const root = '/api/spaces/' + space.id
const chat = root + '/threads/' + thread.id
const call = randomUUID()
const replyId = randomUUID()
const spec = {
    kind: 'choices',
    title: 'Begin review?',
    choices: ['Begin Review', 'Not Now'],
    multiple: false,
    fallback: 'Begin review?\n1. Begin Review\n2. Not Now\n3. Something else',
}
const row = (position, role, parts, extra = {}) => ({
    id: extra.id ?? randomUUID(),
    role,
    position,
    createdAt,
    threadId: thread.id,
    runId: extra.runId,
    runPrincipalUserId: userId,
    authorUserId: role === 'user' ? userId : undefined,
    parts,
})
let messages = []
let connected
const server = http.createServer(async (req, res) => {
    res.setHeader('Content-Security-Policy', policy)
    res.setHeader('Connection', 'close')
    const url = new URL(req.url, 'http://127.0.0.1')
    const path = url.pathname
    const json = (value, status = 200) => {
        res.writeHead(status, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify(value))
    }
    if (shell(req, res, path)) return
    if (path === '/api/antiforgery') {
        res.setHeader('Set-Cookie', 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Lax')
        return json({}, 204)
    }
    if (path === '/api/session')
        return json({ userId, email: 'reader@example.test', displayName: 'Sample reader', spaces: [space] })
    if (path === '/api/account/appearance')
        return json({ themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
    if (path === root + '/bots') return json([bot])
    if (path === root + '/threads') return json([thread])
    if (path === chat || path.endsWith('/main-thread')) return json(thread)
    if (path === root + '/themes') return json([])
    if (path.endsWith('/models')) return json({ botModel: 'sample', botModelName: 'Sample model', models: [] })
    if (path === root + '/voice/options')
        return json({ listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} })
    if (path === chat + '/messages/page') return json({ messages, hasEarlier: false })
    if (path === chat + '/messages') {
        const message = row(1, 'user', [{ kind: 'text', text: 'Review the meetings.' }])
        messages = [message]
        thread.activeRunId = randomUUID()
        return json({ message, run: { id: thread.activeRunId } })
    }
    if (path === chat + '/attachment-rules')
        return json({ maxFileBytes: 1024, maxFilesPerMessage: 3, modelReadsImages: true, hasSandbox: true })
    if (path === root + '/stream' || path.endsWith('/events')) {
        res.writeHead(200, { 'Content-Type': 'text/event-stream' })
        res.write(': sample\n\n')
        if (path.endsWith('/events')) connected.resolve(res)
        return
    }
    if (path === root + '/runs/' + thread.activeRunId) return json({ status: 'running', lastEventSeq: 0 })
    json({}, 404)
})
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
const origin = 'http://127.0.0.1:' + server.address().port
const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const page = await browser.newPage({
                viewport: { width, height: 800 },
                hasTouch: true,
                colorScheme,
            })
            try {
                await exercise(page, width)
                console.log('Live cards passed', width, colorScheme)
            } catch (error) {
                console.error((await page.locator('body').innerText()).slice(-800))
                throw error
            } finally {
                await page.close()
            }
        }
    }
} finally {
    await browser.close()
    server.closeAllConnections()
    server.close()
}

async function exercise(page, width) {
    messages = []
    delete thread.activeRunId
    connected = Promise.withResolvers()
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    await page.goto(origin)
    const input = page.getByTestId('chat-composer')
    if (width === 360 && !(await input.isVisible()))
        await page.getByRole('button', { name: /^Sample reviewer/ }).first().tap()
    await page.getByText('Start a chat with Sample reviewer').waitFor()
    await input.fill('Review the meetings.')
    const send = page.getByRole('button', { name: 'Send', exact: true })
    if (width === 360) await send.tap()
    else await send.press('Enter')
    const stream = await connected.promise
    const runId = thread.activeRunId
    const frame = (seq, type, data) => {
        stream.write(
            'id: ' + seq + '\nevent: ' + type + '\ndata: ' +
                JSON.stringify({ seq, runId, type, data: JSON.stringify(data) }) + '\n\n',
        )
    }
    frame(1, 'run.started', { status: 'running' })
    frame(2, 'tool.requested', {
        toolCallId: call,
        toolName: 'conversation.show',
        title: 'Show a card',
        arguments: JSON.stringify(spec),
        effect: 'allow',
    })
    frame(3, 'tool.completed', {
        toolCallId: call,
        outcome: 'completed',
        isError: false,
        preview: JSON.stringify(spec),
    })
    await page.getByText('Working…').waitFor()
    assert.equal(await page.getByRole('button', { name: 'Choose Begin Review' }).count(), 0)
    assert.equal(await page.getByText('Begin review?', { exact: true }).count(), 0)
    frame(4, 'message.delta', {
        messageId: replyId,
        kind: 'text',
        text: 'Two recordings are ready.\n\n1. **Standup**',
    })
    const reply = page.getByTestId('live-reply')
    await reply.getByRole('heading', { name: 'Standup' }).waitFor().catch(async () => {
        await reply.getByText('Standup', { exact: true }).waitFor()
    })
    const choice = page.getByRole('button', { name: 'Choose Begin Review' })
    await choice.waitFor()
    assert.equal(await choice.isDisabled(), true)
    await page.getByText('Waiting for the reply to finish').waitFor()
    const order = await page.evaluate(() => {
        const live = document.querySelector('[data-testid=live-reply]')
        const card = [...document.querySelectorAll('button')].find(node => node.getAttribute('aria-label') === 'Choose Begin Review' || node.textContent?.includes('Begin Review'))
        return live && card ? live.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING : 0
    })
    assert.ok(order, 'the formatted card stays below the streaming reply')
    messages = [
        messages[0],
        row(2, 'assistant', [{ kind: 'tool_call', toolCallId: call, toolName: 'conversation_show', arguments: JSON.stringify(spec) }], { runId }),
        row(3, 'tool', [{ kind: 'tool_result', toolCallId: call, isError: false, result: JSON.stringify(spec) }], { runId }),
        row(4, 'assistant', [{ kind: 'text', text: 'Two recordings are ready.\n\n1. **Standup**' }], { id: replyId, runId }),
    ]
    delete thread.activeRunId
    frame(5, 'run.completed', { status: 'completed' })
    stream.end()
    await page.getByRole('button', { name: 'Choose Begin Review', disabled: false }).waitFor()
    assert.equal(await page.getByText('Waiting for the reply to finish').count(), 0)
    assert.equal(errors.length, 0)
}
