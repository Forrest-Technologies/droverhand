// Standalone offline proof. Run after npm run browser.
// Set DROVER_TOOL_SHOTS to a directory to capture each width and mode.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { contrast } from '../src/themeColor.ts'
import { client, shellFiles } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const origin = 'https://sample.example.test'
const policy = await contentSecurityPolicy()
const space = { id: randomUUID(), name: 'Sample team', slug: 'sample', role: 'owner', kind: 'team' }
const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
const bot = { id: randomUUID(), name: 'Sample planner', handle: 'planner', status: 'active', model: 'sample-planner', avatar: {} }
const createdAt = '2026-12-26T12:00:00Z'
const thread = { id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: createdAt }
const run = randomUUID()
const [read, listing] = [randomUUID(), randomUUID()]
const reply = [
    'The weekend notes say the **northern trail is closed**. This is the check I would add:',
    '```ts\n// Skip closed trails\nexport function open(trails: Trail[]) {\n    return trails.filter((trail) => trail.status !== "closed")\n}\n```',
    '```json\n{"trail":"northern","closed":true,"until":"2026-12-28"}\n```',
].join('\n\n')
const row = (role, parts, position) => ({
    id: randomUUID(), threadId: thread.id, role, createdAt, position, runId: run,
    authorUserId: user.userId, runPrincipalUserId: user.userId, parts,
})
const messages = [
    row('user', [{ kind: 'text', text: 'Check the weekend trail notes.' }], 1),
    row('assistant', [
        { kind: 'tool_call', toolCallId: read, toolName: 'files_read', arguments: JSON.stringify({ path: 'notes/weekend.md', lines: 40 }) },
        { kind: 'tool_call', toolCallId: listing, toolName: 'shell_run', arguments: JSON.stringify({ command: 'ls reports' }) },
    ], 2),
    row('tool', [
        { kind: 'tool_result', toolCallId: read, isError: false, result: JSON.stringify({ text: 'Northern trail closed through Sunday.\nSouthern loop open.', truncated: false }) },
        { kind: 'tool_result', toolCallId: listing, isError: true, result: JSON.stringify({ error: 'ls: reports: No such file or directory', exitCode: 1 }) },
    ], 3),
    row('assistant', [{ kind: 'text', text: reply }], 4),
]

function hex(rgb) {
    assert.match(rgb, /^rgb\(/)
    return '#' + rgb.match(/\d+/g).slice(0, 3).map(value => Number(value).toString(16).padStart(2, '0')).join('')
}

async function inkOf(words) {
    const { fill, ink } = await words.evaluate(node => {
        let fill
        for (let el = node; el; el = el.parentElement) {
            const style = getComputedStyle(el)
            if (!fill && style.backgroundColor !== 'rgba(0, 0, 0, 0)') fill = style.backgroundColor
        }
        return { fill, ink: getComputedStyle(node).color }
    })
    assert.ok(contrast(hex(ink), hex(fill)) >= 4.5, ink + ' on ' + fill)
    return hex(ink)
}

async function exercise(page, width, mode) {
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    await page.route('**/*', route => {
        const req = route.request()
        const url = new URL(req.url())
        assert.equal(url.origin, origin)
        const path = url.pathname
        if (req.isNavigationRequest() || shellFiles.includes(path.slice(1))) return route.fulfill({
            path: join(client, 'dist/browser', req.isNavigationRequest() ? 'index.html' : path.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        const json = value => route.fulfill({ json: value })
        if (path === '/api/session') return json(user)
        if (path === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (path.endsWith('/appearance')) return route.fulfill({ status: 404, json: {} })
        if (path.endsWith('/bots')) return json([bot])
        if (path.endsWith('/threads')) return json([thread])
        if (path.endsWith('/messages/page')) return json({ messages, hasEarlier: false })
        if (path.endsWith('/models')) return json({ botModel: 'sample', botModelName: 'Sample model', models: [] })
        if (path.endsWith('/stream')) return route.fulfill({ contentType: 'text/event-stream', body: ': sample\n\n' })
        if (path.endsWith('/skill-proposals')) return json({ proposals: [] })
        if (path.endsWith(thread.id) || path.endsWith(bot.id + '/main-thread')) return json(thread)
        return json([])
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const capture = async name => {
        assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), 'no sideways scroll')
        if (process.env.DROVER_TOOL_SHOTS) await page.screenshot({
            path: join(process.env.DROVER_TOOL_SHOTS, [name, width, mode].join('-') + '.png'), fullPage: false,
        })
    }
    const chat = page.getByText('northern trail is closed', { exact: true })
    await page.goto(origin + '/chats/' + thread.id)
    await chat.waitFor()

    // Simple is the default: the call is named and nothing opens it.
    await button('2 tool calls').press('Enter')
    await page.getByText('files_read', { exact: true }).waitFor()
    assert.equal(await button('Show details of files_read').count(), 0)

    // Every code block names its language at the start and copies from an icon at the end.
    const typescript = page.getByText('TypeScript', { exact: true })
    await typescript.waitFor()
    const copyCode = button('Copy code').first()
    assert.equal((await copyCode.innerText()).trim(), '')
    const [label, copy] = [await typescript.boundingBox(), await copyCode.boundingBox()]
    assert.ok(label.x < copy.x && Math.abs(label.y + label.height / 2 - (copy.y + copy.height / 2)) < copy.height)
    const keyword = page.getByText('export', { exact: true })
    assert.notEqual(await inkOf(keyword), await inkOf(page.getByText('Check the weekend trail notes.', { exact: true })))
    await page.getByText('"until"', { exact: true }).waitFor()
    assert.ok((await page.getByTestId('chat-history').innerText()).includes('{\n  "trail": "northern",\n  "closed": true,'))
    await capture('simple')

    await page.goto(origin + '/settings')
    await button('Chat on this device').click()
    await page.getByText('Chat tool call details', { exact: true }).waitFor()
    await button('Verbose').press('Enter')
    await page.locator('[aria-label="Verbose"][aria-pressed="true"]').waitFor()
    await page.getByText('Open a tool call to read what the bot sent and what came back.', { exact: true }).waitFor()
    await capture('setting')
    await button('Close chat preferences').click()
    await page.goto(origin + '/chats/' + thread.id)
    await chat.waitFor()
    await button('2 tool calls').press('Enter')

    const details = button('Show details of files_read')
    await details.waitFor()
    assert.equal(await details.getAttribute('aria-expanded'), 'false')
    if (width === 360) await details.tap()
    else await details.press('Enter')
    const hide = button('Hide details of files_read')
    await hide.waitFor()
    assert.equal(await hide.getAttribute('aria-expanded'), 'true')
    await page.getByText('Arguments', { exact: true }).waitFor()
    await page.getByText('"notes/weekend.md"', { exact: true }).waitFor()
    const key = page.getByText('"path"', { exact: true })
    const value = page.getByText('"notes/weekend.md"', { exact: true })
    assert.notEqual(await inkOf(key), await inkOf(value))
    await inkOf(page.getByText('40', { exact: true }))
    const argumentsCopy = button('Copy arguments')
    assert.equal((await argumentsCopy.innerText()).trim(), '')
    await button('Copy result').waitFor()
    await argumentsCopy.click()
    await page.getByText('Copied', { exact: true }).waitFor()
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()),
        JSON.stringify({ path: 'notes/weekend.md', lines: 40 }, null, 2))

    const failed = button('Show details of shell_run, failed')
    assert.match(await failed.innerText(), /Failed/)
    await failed.click()
    await page.getByText('Error', { exact: true }).waitFor()
    await button('Copy error').waitFor()
    await capture('verbose')

    await hide.press('Enter')
    await details.waitFor()
    assert.equal(await page.getByText('"notes/weekend.md"', { exact: true }).count(), 0)
    assert.deepEqual(errors, [])
}

const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280]) for (const mode of ['dark', 'light']) {
        const context = await browser.newContext({
            viewport: { width, height: 900 }, hasTouch: width === 360, colorScheme: mode, reducedMotion: 'reduce',
            serviceWorkers: 'block', permissions: ['clipboard-read', 'clipboard-write'],
        })
        try {
            await exercise(await context.newPage(), width, mode)
            console.log('Tool call details passed', width, mode)
        } finally {
            await context.close()
        }
    }
} finally {
    await browser.close()
}
