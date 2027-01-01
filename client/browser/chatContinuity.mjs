// Run from client after npm run browser. Only the loopback sample answers requests.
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
const createdAt = '2026-12-19T11:00:00Z'
const thread = { id: randomUUID(), botId: bot.id, isMain: true, isShared: false, lastActivityAt: createdAt }
const root = '/api/spaces/' + space.id
const chat = root + '/threads/' + thread.id
const row = (position, text, role = 'assistant') => ({
    id: randomUUID(),
    role,
    position,
    createdAt,
    threadId: thread.id,
    authorUserId: role === 'user' ? userId : undefined,
    parts: [{ kind: 'text', text }],
})
const rows = Array.from({ length: 24 }, (_, i) =>
    row(
        i + 71,
        'Review ' +
            (i + 1) +
            '. ' +
            'Check the sample invitation and the location before sending it to the group. '.repeat(2),
    ),
)
// Full 55-message page (>= pageSize 50) exercises VirtualizedList windowing on prepend.
const previous = Array.from({ length: 55 }, (_, i) => row(i + 16, 'Earlier sample note ' + (i + 1)))
const oldest = Array.from({ length: 15 }, (_, i) => row(i + 1, 'Oldest sample note ' + (i + 1)))
let messages, connected, historyFailure, hold, sendFailure, resume, read, cursor
const sent = []
const server = http.createServer(async (req, res) => {
    res.setHeader('Content-Security-Policy', policy)
    // Isolate UI retries. Chromium may transparently replay a POST on a stale pooled socket.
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
    if (path === chat + '/messages/page') {
        cursor = url.searchParams.get('from')
        await read?.promise
        if (historyFailure) return json({}, 503)
        const before = url.searchParams.get('before')
        if (before === rows[0].id) return json({ messages: previous, hasEarlier: true })
        if (before === previous[0].id) return json({ messages: oldest, hasEarlier: false })
        return json({ messages, hasEarlier: messages.length > 0 })
    }
    if (path === chat + '/messages') {
        let body = ''
        for await (const chunk of req) body += chunk
        sent.push(JSON.parse(body))
        await hold?.promise
        if (sendFailure === 'refused') return json({}, 503)
        const message = row(messages.length + 11, sent.at(-1).text, 'user')
        for (const id of sent.at(-1).fileIds ?? [])
            message.parts.push({ kind: 'file', file: { id, name: 'Sample invitation.txt', size: 5 } })
        messages = [...messages, message]
        if (sendFailure === 'lost') return res.destroy()
        thread.activeRunId = randomUUID()
        return json({ message, run: { id: thread.activeRunId } })
    }
    if (path === chat + '/attachment-rules')
        return json({
            maxFileBytes: 1024,
            maxFilesPerMessage: 3,
            modelReadsImages: true,
            hasSandbox: true,
        })
    if (path === chat + '/files')
        return json(
            {
                id: randomUUID(),
                name: url.searchParams.get('name'),
                size: 5,
                kind: 'text',
                contentType: 'text/plain',
            },
            201,
        )
    if (path === root + '/stream' || path.endsWith('/events')) {
        if (path.endsWith('/events')) await resume?.promise
        res.writeHead(200, { 'Content-Type': 'text/event-stream' })
        res.write(': sample\n\n')
        if (path.endsWith('/events')) connected.resolve(res)
        return
    }
    if (path === root + '/runs/' + thread.activeRunId) return json({ status: 'running', lastEventSeq: 2 })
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
                reducedMotion: colorScheme === 'light' ? 'reduce' : 'no-preference',
            })
            try {
                const deadline = AbortSignal.timeout(30000)
                await Promise.race([
                    exercise(page, width, colorScheme),
                    new Promise((_, reject) => deadline.addEventListener('abort', () => reject(deadline.reason))),
                ])
                console.log('Chat continuity passed', width, colorScheme)
            } catch (error) {
                console.error((await page.locator('body').innerText()).slice(-600))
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

async function exercise(page, width, mode) {
    messages = []
    sent.length = 0
    delete thread.activeRunId
    connected = Promise.withResolvers()
    sendFailure = 'refused'
    let submissions = 0
    page.on('request', request => {
        if (request.url() === origin + chat + '/messages' && request.method() === 'POST') submissions++
    })
    const errors = []
    page.on('pageerror', error => errors.push(error))
    page.setDefaultTimeout(5000)
    const button = name => page.getByRole('button', { name, exact: true })
    const history = page.getByTestId('chat-history')
    const input = page.getByTestId('chat-composer')
    const file = 'Sample invitation with directions and a very long venue name.txt'
    const remove = button('Remove ' + file)
    const jump = button('Jump to latest')
    const act = name => (width === 360 ? button(name).tap() : button(name).press('Enter'))
    const capture = async name => {
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
        if (process.env.DROVER_CHAT_CAPTURES)
            await page.screenshot({
                path: process.env.DROVER_CHAT_CAPTURES + '/' + width + '-' + mode + '-' + name + '.png',
            })
    }
    const open = async () => {
        await page.goto(origin)
        if (width === 360 && !(await input.isVisible()))
            await page
                .getByRole('button', { name: /^Sample reviewer/ })
                .first()
                .tap()
    }
    const bottom = async () => {
        await page.waitForFunction(() => {
            const list = document.querySelector('[data-testid=chat-history]')
            return list && list.scrollHeight - list.scrollTop - list.clientHeight <= 1
        })
    }
    await open()
    await page.getByText('Start a chat with Sample reviewer').waitFor()
    await capture('empty')
    const draft = 'Could you check the location on this invitation?'
    await input.fill(draft)
    const picker = page.waitForEvent('filechooser')
    await act('Attach file')
    await (await picker).setFiles({ name: file, mimeType: 'text/plain', buffer: Buffer.from('hello') })
    await remove.waitFor()
    read = Promise.withResolvers()
    historyFailure = true
    await open()
    await remove.waitFor()
    await page.getByText('Loading conversation…').waitFor()
    await capture('loading')
    assert.equal(await input.inputValue(), draft)
    read.resolve()
    read = undefined
    await button('Try again').waitFor()
    assert.ok(await input.isEditable())
    await capture('offline')
    historyFailure = false
    messages = rows
    thread.activeRunId = randomUUID()
    await act('Try again')
    await button('Stop').waitFor()
    let stream = await connected.promise
    const reply = randomUUID()
    const runId = thread.activeRunId
    function frame(seq, type, data) {
        stream.write(
            'id: ' +
                seq +
                '\nevent: ' +
                type +
                '\ndata: ' +
                JSON.stringify({ seq, runId, type, data: JSON.stringify(data) }) +
                '\n\n',
        )
    }
    const delta = (seq, text) => frame(seq, 'message.delta', { messageId: reply, kind: 'text', text })
    frame(1, 'run.started', { status: 'running' })
    const directions = '## Directions\n\nThe directions mention **the *station***.'
    async function checkDirections(container) {
        await container.getByRole('heading', { name: 'Directions', exact: true }).waitFor()
        const station = container.getByText('station', { exact: true })
        assert.deepEqual(await station.evaluate(node => {
            const style = getComputedStyle(node)
            return [style.fontWeight, style.fontStyle]
        }), ['700', 'italic'])
    }
    delta(2, directions)
    await checkDirections(page.getByTestId('live-reply'))
    await page.getByTestId('live-reply').waitFor()
    await bottom()
    await history.press('PageUp')
    await jump.waitFor()
    await page.waitForFunction(() => {
        const list = document.querySelector('[data-testid=chat-history]')
        return list.scrollHeight - list.clientHeight - list.scrollTop > list.clientHeight / 2
    })
    // The history emits one last, throttled scroll event after the keyboard scroll ends.
    await page.waitForTimeout(500)
    const offset = () => history.evaluate(node => node.scrollTop)
    const held = await offset()
    assert.ok(held > 0)
    const more = ' The south entrance is beside the library.'.repeat(60)
    delta(3, more)
    await page.getByText(/south entrance/).waitFor()
    await capture('reading')
    assert.equal(await offset(), held)
    connected = Promise.withResolvers()
    resume = Promise.withResolvers()
    stream.end()
    await page.getByText(/You can keep drafting/).waitFor()
    await input.fill(draft + ' Check the time too.')
    assert.ok(await button('Queue').isDisabled())
    await remove.waitFor()
    await capture('reconnecting')
    assert.equal(await offset(), held)
    resume.resolve()
    resume = undefined
    stream = await connected.promise
    delta(3, more)
    delta(4, ' Use the south entrance.')
    await page.getByText(/Use the south entrance/).waitFor()
    assert.equal(await offset(), held)
    assert.equal(await input.evaluate(node => node === document.activeElement), true)
    // Simulate a background/foreground lifecycle on the same mounted browser screen.
    const visibility = value =>
        page.evaluate(value => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, value })
            document.dispatchEvent(new Event('visibilitychange'))
        }, value)
    const priorText = await page.getByTestId('live-reply').innerText()
    connected = Promise.withResolvers()
    await visibility('hidden')
    await page.getByRole('button', { name: 'Queue', disabled: true }).waitFor()
    await visibility('visible')
    stream = await connected.promise
    frame(1, 'run.started', { status: 'running' })
    delta(2, directions)
    await page.getByRole('button', { name: 'Queue', disabled: false }).waitFor()
    await capture('foreground')
    assert.equal(await page.getByTestId('live-reply').innerText(), priorText)
    assert.equal(await offset(), held)
    delta(3, more)
    delta(4, ' Use the south entrance.')
    await act('Jump to latest')
    await bottom()
    assert.equal(await history.evaluate(node => node === document.activeElement), true)
    await jump.waitFor({ state: 'hidden' })
    const time = ' The event starts at noon.'.repeat(15)
    delta(5, time)
    await page.getByText(/starts at noon/).waitFor()
    await bottom()
    read = Promise.withResolvers()
    historyFailure = true
    await history.press('Home')
    await jump.waitFor()
    await page.getByText('Loading earlier messages…').waitFor()
    read.resolve()
    read = undefined
    await button('Try again').waitFor()
    assert.ok(await input.isEditable())
    assert.equal(await button('Newer messages').count(), 0)
    historyFailure = false
    read = Promise.withResolvers()
    await act('Try again')
    await page.getByText('Loading earlier messages…').waitFor()
    const anchorTopBefore = await page
        .locator('[data-row="' + rows[0].id + '"]')
        .evaluate(node => node.getBoundingClientRect().top)
    read.resolve()
    read = undefined
    // Full 55-message page (>= pageSize 50) prepends cleanly without double-shift teleportation.
    await page.getByText('Earlier sample note 55', { exact: true }).waitFor()
    assert.equal(await button('Newer messages').count(), 0)
    await page.waitForFunction(() => document.querySelector('[data-testid=chat-history]').scrollTop > 0)
    // Wait past the 300ms prepend settle window to confirm VirtualizedList remount does not double-shift.
    await page.waitForTimeout(350)
    const anchorTopAfter = await page
        .locator('[data-row="' + rows[0].id + '"]')
        .evaluate(node => node.getBoundingClientRect().top)
    assert.ok(
        Math.abs(anchorTopAfter - anchorTopBefore) <= 2,
        `expected anchor row top to stay stable after 55-row prepend (before=${anchorTopBefore}, after=${anchorTopAfter})`,
    )
    // Scroll to the top of the prepended page to trigger a second infinite-scroll load to the start.
    await history.focus()
    await history.press('Home')
    await page.getByText('Oldest sample note 15', { exact: true }).waitFor()
    assert.equal(await button('Earlier messages').count(), 0)
    assert.equal(await button('Newer messages').count(), 0)
    await page.getByTestId('live-reply').waitFor()
    await button('Jump to latest').click()
    await page.getByTestId('live-reply').waitFor()
    await bottom()
    await history.press('Home')
    await jump.waitFor()
    await page.waitForFunction(() => document.querySelector('[data-testid=chat-history]').scrollTop === 0)
    const final = await page.getByTestId('live-reply').innerText()
    messages = [...rows, { ...row(95, directions + more + ' Use the south entrance.' + time), id: reply }]
    delete thread.activeRunId
    read = Promise.withResolvers()
    frame(6, 'run.completed', { status: 'completed' })
    await page.getByText('Updating conversation…').waitFor()
    await page.getByTestId('live-reply').waitFor()
    historyFailure = true
    read.resolve()
    read = undefined
    await button('Try again').waitFor()
    assert.equal(await page.getByTestId('live-reply').innerText(), final)
    assert.ok(await button('Send').isDisabled())
    historyFailure = false
    await act('Try again')
    await button('Try again').waitFor({ state: 'hidden' })
    await page.getByTestId('live-reply').waitFor({ state: 'hidden' })
    assert.equal(cursor, previous[29].id)
    assert.equal(await offset(), 0)
    assert.equal(await input.inputValue(), draft + ' Check the time too.')
    await remove.waitFor()
    await jump.press('Space')
    await bottom()
    await checkDirections(history)
    const actions = page.getByRole('button', { name: /^Message actions/ }).last()
    await actions.press('Shift+F10')
    await button('Close message').waitFor()
    assert.ok(await button('Close message').evaluate(node => node === document.activeElement))
    await page.keyboard.press('Escape')
    await actions.waitFor()
    assert.ok(await actions.evaluate(node => node === document.activeElement))
    hold = Promise.withResolvers()
    await input.press('Control+Enter')
    await page.getByText(/^Sending…/).waitFor()
    await input.fill('Include the map.')
    await input.press('Control+Enter')
    await remove.waitFor()
    await capture('pending')
    hold.resolve()
    hold = undefined
    await button('Check latest messages').waitFor()
    await capture('failure')
    assert.equal(await input.inputValue(), draft + ' Check the time too.\nInclude the map.')
    assert.ok(await button('Send').isDisabled())
    historyFailure = true
    await act('Check latest messages')
    await page.getByText(/503/).waitFor()
    await input.press('Control+Enter')
    assert.ok(await button('Send').isDisabled())
    historyFailure = false
    await button('Check latest messages').click()
    await page.getByText('Check the latest messages before sending your draft again.').waitFor()
    assert.equal(sent.length, 1)
    sendFailure = 'lost'
    await act('Send')
    await act('Check latest messages')
    await button('Clear draft').waitFor()
    await input.press('Control+Enter')
    assert.ok(await button('Send').isDisabled())
    await capture('matching')
    await act('Clear draft')
    await remove.waitFor({ state: 'hidden' })
    assert.equal(submissions, 2)
    assert.equal(sent.length, 2)
    assert.deepEqual(sent[1].fileIds, sent[0].fileIds)
    assert.equal(sent[1].fileIds.length, 1)
    assert.equal(await input.inputValue(), '')
    assert.equal(await remove.count(), 0)
    sendFailure = undefined
    await input.fill('Thank you for checking.')
    connected = Promise.withResolvers()
    await act('Send')
    await button('Stop').waitFor()
    assert.equal(sent.length, 3)
    assert.equal(await input.inputValue(), '')
    assert.equal(submissions, 3)
    stream = await connected.promise
    const longReply = 'The sample route starts at the station. '.repeat(80)
    const data = JSON.stringify({ kind: 'text', text: longReply, messageId: randomUUID() })
    const event = { seq: 1, runId: thread.activeRunId, type: 'message.delta', data }
    stream.write('id: 1\nevent: message.delta\ndata: ' + JSON.stringify(event) + '\n\n')
    await jump.waitFor()
    await page.waitForFunction(() => {
        const top = name => document.querySelector('[data-testid=' + name + ']').getBoundingClientRect().top
        return Math.abs(top('live-reply') - top('chat-history')) < 2
    })
    await capture('paused')
    await act('Jump to latest')
    await bottom()
    assert.deepEqual(errors, [])
}
