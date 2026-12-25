// Run after npm run browser. Serve the built shell entirely from Playwright routes.
// Only the two streaming actions use an in-memory double at the scoped request boundary.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdir, readFile } from 'node:fs/promises'
import { chromiumPath, loadPlaywright, openMore } from './playwright.mjs'

const out = new URL('../dist/browser/', import.meta.url)
const read = name => readFile(new URL(name, out), 'utf8')
const source = await read('app.js')
const seam = 'return transport(action, args, onEvent);'
assert.equal(source.split(seam).length, 2)
const app = source.replace(seam, `
    if (action === 'sandboxTerminal' || action === 'sandboxLiveScreen') return globalThis.sample.open(action, args);
    ${seam}`)
const origin = 'https://sandbox.example.test'
const { chromium } = await loadPlaywright()
const browser = await chromium.launch({ executablePath: await chromiumPath() })
try {
    for (const width of [360, 1280]) for (const colorScheme of ['dark', 'light']) {
        const context = await browser.newContext({ colorScheme, viewport: { width, height: 820 },
            hasTouch: true, serviceWorkers: 'block', reducedMotion: 'reduce' })
        try {
            await check(await context.newPage(), width, colorScheme)
            console.log('Sandbox UI passed', width, colorScheme)
        } finally { await context.close() }
    }
} finally { await browser.close() }

async function check(page, width, theme) {
    const errors = []
    page.on('pageerror', e => errors.push(e.name))
    page.setDefaultTimeout(5000)
    const space = randomUUID()
    const bot = { id: randomUUID(), name: 'Sample trail survey', handle: 'survey', status: 'active', model: 'sample' }
    const status = { available: true, hasSandbox: true, state: 'running', desktop: true,
        desktopOffered: true, botWorking: true, terminal: true, screenStream: true }
    const session = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner',
        spaces: [{ id: space, name: 'Sample team', role: 'owner', slug: 'sample', kind: 'team' }] }
    const run = { id: randomUUID(), botId: bot.id, threadId: randomUUID(), status: 'waiting', attempt: 1 }
    run.rootRunId = run.id
    const call = { ...run, id: randomUUID(), runId: run.id, botName: bot.name, kind: 'takeover',
        toolName: 'computer.handover', arguments: JSON.stringify({ reason: 'Finish the sample survey.' }) }
    let takeovers = 0, answer, snapshots = 0, commands = 0
    await page.addInitScript(({ space, bot, email }) => {
        const sample = globalThis.sample = {
            writes: [], inputs: [], grants: 0, releases: 0, closes: 0, opened: 0,
            frame(label) {
                const canvas = document.createElement('canvas')
                canvas.width = 1024
                canvas.height = 768
                const pen = canvas.getContext('2d')
                pen.fillStyle = '#f2eee2'
                pen.fillRect(0, 0, 1024, 768)
                pen.fillStyle = '#303337'
                pen.font = '42px sans-serif'
                pen.fillText(label, 110, 160)
                pen.strokeRect(110, 220, 800, 80)
                return { screenshot: canvas.toDataURL(), width: 1024, height: 768, view: 'sample' }
            },
            async open(action, args) {
                if (args.space !== space || args.bot !== bot || args.account !== email) throw Error()
                sample.opened++
                if (sample.unsupported) throw Error('sample refusal')
                sample.channel = args
                const close = () => { sample.closes++ }
                if (action === 'sandboxTerminal') {
                    args.onData('Sample shell\r\n' + 'sample/output/'.repeat(16) + '\r\n$ ')
                    return { close, resize: (cols, rows) => { sample.size = [cols, rows] },
                        write: value => sample.writes.push(value) }
                }
                args.onFrame(sample.frame('Sample survey'))
                return {
                    close,
                    takeControl() {
                        sample.grants++
                        return new Promise((resolve, reject) => { sample.grant = resolve; sample.refuse = reject })
                    },
                    async releaseControl() {
                        sample.releases++
                        if (sample.rejectRelease) throw Error('sample refusal')
                    },
                    async input(event) {
                        if (sample.rejectInput) throw Error('sample private input')
                        sample.inputs.push(event)
                    },
                }
            },
        }
    }, { space, bot: bot.id, email: session.email })
    await page.route('**/*', async route => {
        const url = new URL(route.request().url())
        assert.equal(url.origin, origin)
        const path = url.pathname
        const reply = json => route.fulfill({ json })
        if (path === '/') return route.fulfill({ contentType: 'text/html', body: await read('index.html') })
        if (path === '/app.js' || path === '/boot.js') return route.fulfill({
            contentType: 'text/javascript', body: path === '/app.js' ? app : await read('boot.js'),
        })
        if (path === '/api/session') return reply(session)
        if (path === '/api/antiforgery') return route.fulfill({ status: 204,
            headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/' } })
        if (path === '/api/account/appearance') return reply({ themeId: 'daybreak', mode: theme, accent: 'theme', liveness: 'trail-ticker' })
        if (path.endsWith('/bots')) return reply([bot])
        if (path.endsWith('/sandbox')) return reply(status)
        if (path.endsWith('/sandbox/commands')) {
            commands++
            return reply({ exitStatus: 0, stdout: '/sample', stderr: '', truncated: false, timedOut: false, newSandbox: false })
        }
        if (path.endsWith('/sandbox/screen')) {
            snapshots++
            assert.equal(url.search, '?wake=false')
            const frame = await page.evaluate(() => sample.frame('Sample snapshot'))
            return route.fulfill({ contentType: 'image/png', body: Buffer.from(frame.screenshot.split(',')[1], 'base64') })
        }
        if (path.endsWith('/runs')) return reply({ runs: [] })
        if (path.endsWith('/runs/waiting')) return reply({ calls: answer ? [] : [call] })
        if (path.endsWith('/takeover')) { takeovers++; return reply(run) }
        if (path.endsWith('/handback')) { answer = route.request().postDataJSON(); return reply(run) }
        return reply([])
    })
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const act = name => width === 360 ? button(name).tap() : button(name).press('Enter')
    const words = text => page.getByText(text).first().waitFor()
    async function inspect(state) {
        assert.deepEqual(errors, [])
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('[role=button],input,textarea')].every(node => {
                const box = node.getBoundingClientRect()
                return !box.width || (box.left >= -1 && box.right <= innerWidth + 1 && box.height >= 44)
            })), state)
        if (process.env.SANDBOX_PROOF) {
            await mkdir(process.env.SANDBOX_PROOF, { recursive: true })
            await page.screenshot({ path: process.env.SANDBOX_PROOF + '/' + width + '-' + theme + '-' + state + '.png' })
        }
    }
    await page.goto(origin)
    await openMore(page)
    await act('Crew')
    for (const capability of [undefined, false]) {
        status.terminal = capability
        await act('Sandbox for ' + bot.name)
        await button('Run command').waitFor()
        assert.equal(await button('Open terminal').count(), 0)
        await act('Back to crew')
    }
    status.terminal = true
    await act('Sandbox for ' + bot.name)
    await act('Open terminal')
    await words('Sample shell')
    await inspect('terminal')
    await page.keyboard.type('pwd')
    await page.keyboard.press('Enter')
    await page.keyboard.press('ArrowUp')
    await page.keyboard.press('Control+Shift+Escape')
    assert.ok(await button('Stop').evaluate(node => node === document.activeElement))
    await act('Stop')
    assert.deepEqual(await page.evaluate(() => sample.writes), ['p', 'w', 'd', '\r', '\x1b[A', '\x03'])
    assert.ok(await page.evaluate(() => sample.size.every(n => n > 0)))
    await page.evaluate(() => {
        sample.channel.onData('output before detach')
        sample.channel.onClose()
        sample.channel.onData('sample stale output')
    })
    await words('This terminal closed.')
    await inspect('closed')
    assert.ok(await page.evaluate(() => sample.channel.signal.aborted && sample.closes === 1))
    assert.equal(await page.getByText('sample stale output').count(), 0)
    await act('Back to console')
    await act('View screen')
    await words('View only')
    await inspect('watching')
    const picture = page.getByLabel(bot.name + ' screen, view only').first()
    const old = await picture.evaluate(node => node.parentElement.innerHTML)
    await page.evaluate(() => sample.channel.onFrame(sample.frame('Updated sample survey')))
    await page.waitForFunction(old => document.querySelector('[aria-label$="screen, view only"]').parentElement.innerHTML !== old, old)
    assert.equal(await page.getByLabel('Screen keyboard').count(), 0)
    await act('Take control')
    await words('Requesting exclusive control')
    await page.keyboard.type('x')
    assert.equal(await page.evaluate(() => sample.inputs.length), 0)
    await page.evaluate(() => sample.refuse())
    await words('Couldn’t take control')
    await inspect('denied')
    await act('Take control')
    await page.evaluate(() => sample.grant())
    await words('You have exclusive control')
    await inspect('control')
    await page.keyboard.type('0123456789')
    assert.equal(await page.evaluate(() => sample.inputs.map(e => e.text).join('')), '0123456789')
    const image = page.getByLabel(bot.name + ' screen, exclusive control').first()
    const box = await image.boundingBox()
    const x = box.x + box.width / 2, y = box.y + box.height / 2
    if (width === 360) await page.touchscreen.tap(x, y)
    else await page.mouse.click(x, y)
    await page.waitForFunction(() => sample.inputs.length === 11)
    const click = await page.evaluate(() => sample.inputs.at(-1))
    assert.ok(click.kind === 'click' && Math.abs(click.x - 512) < 5 && Math.abs(click.y - 384) < 5)
    if (width !== 360) {
        await page.mouse.click(x, y, { button: 'middle' })
        await page.mouse.move(x, y)
        await page.mouse.down()
        await page.mouse.move(x + 60, y + 60)
        await page.mouse.up()
        await page.mouse.wheel(0, 100)
        await page.waitForFunction(() => sample.inputs.length === 14)
        assert.deepEqual(await page.evaluate(() => sample.inputs.slice(-3).map(e => e.kind)), ['click', 'drag', 'scroll'])
        assert.equal(await page.evaluate(() => sample.inputs.at(-3).button), 'middle')
    }
    await page.getByLabel('Screen keyboard').focus()
    await page.keyboard.press('Control+Shift+Escape')
    await words('View only')
    assert.equal(await page.evaluate(() => sample.releases), 1)
    await page.evaluate(() => sample.channel.onClose('sample drop'))
    await words('Reconnecting')
    await inspect('reconnecting')
    await words('View only')
    assert.equal(await page.evaluate(() => sample.grants), 2)
    await act('Take control')
    await page.evaluate(() => { sample.grant(); sample.rejectRelease = true })
    await act('Hand back')
    await words('Connection ended')
    assert.equal(await page.getByLabel('Screen keyboard').count(), 0)
    await act('Reconnect')
    await act('Take control')
    await page.evaluate(() => { sample.grant(); sample.rejectInput = true; sample.rejectRelease = false })
    await words('You have exclusive control')
    await page.keyboard.press('Enter')
    await words('Connection ended')
    assert.ok(!(await page.locator('body').innerText()).includes('sample private input'))
    await inspect('failed')
    await act('Reconnect')
    await act('Take control')
    await words('Requesting exclusive control')
    await page.evaluate(() => {
        Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
        document.dispatchEvent(new Event('visibilitychange'))
        sample.grant()
        sample.channel.onFrame(sample.frame('Stale sample'))
        delete document.visibilityState
        document.dispatchEvent(new Event('visibilitychange'))
    })
    await words('Disconnected while the app was hidden')
    assert.ok(await page.evaluate(() => sample.channel.signal.aborted))
    assert.equal(await page.getByLabel('Screen keyboard').count(), 0)
    assert.equal(await page.getByLabel(/screen, view only|screen, exclusive control/).count(), 0)
    await act('Back to console')
    await page.evaluate(() => { sample.unsupported = true; sample.rejectInput = false })
    await act('Open terminal')
    await words('Interactive terminal unavailable')
    await act('Run a single command')
    await page.getByLabel('Shell command').fill('pwd')
    await act('Run command')
    await words('/sample')
    assert.equal(commands, 1)
    await act('View screen')
    await words('Live screen unavailable')
    await button('Enable input').waitFor()
    await act('Refresh screen')
    await button('Enable input').waitFor()
    assert.equal(snapshots, 2)
    await inspect('snapshot')
    status.state = 'paused'
    await act('Back to console')
    await button('Resume').waitFor()
    assert.equal(await button('Open terminal').count(), 0)
    assert.equal(await button('View screen').count(), 0)
    await inspect('paused')
    status.state = 'running'
    await page.evaluate(() => { sample.unsupported = false })
    await act('Back to crew')
    await page.goto(origin)
    await act('Runs')
    await act('Waiting for me')
    await act(/Sample trail survey, Takeover/)
    await act('Take over screen')
    await words('Requesting exclusive control')
    assert.equal(takeovers, 1)
    await page.evaluate(() => sample.grant())
    await words('You have exclusive control')
    await inspect('takeover')
    await page.keyboard.press('Escape')
    await page.waitForFunction(() => sample.inputs[0]?.keys?.[0] === 'escape')
    await page.keyboard.press('Control+Shift+Escape')
    await words('View only')
    assert.equal(answer, undefined)
    await act('Take control')
    await page.evaluate(() => sample.grant())
    await words('You have exclusive control')
    await act('Hand back as done')
    await words('Nothing is waiting for you.')
    assert.deepEqual(answer, { done: true })
    assert.ok(await button('Waiting for me').evaluate(node => node === document.activeElement))
    assert.ok(await page.evaluate(() => sample.channel.signal.aborted && sample.releases === 2))
    assert.deepEqual(errors, [])
}
