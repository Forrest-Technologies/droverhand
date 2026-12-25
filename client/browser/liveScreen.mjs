// What a bot does on a person's own computer, shown in the conversation while it happens.
// Everything here is labeled sample data. The picture is drawn here and shows no real screen.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { everySize, skillHost } from './skillHost.mjs'

export async function checkLiveScreen(browser, out) {
    await everySize(browser, follow, out)
}

const source = shown => shown.getAttribute('src')

async function follow(page, size) {
    const pictures = new Map()
    const reads = []
    const run = randomUUID()
    const host = await skillHost(page, size, ({ endpoint, query }) => {
        const call = /^\/connectors\/screens\/(.+)$/.exec(endpoint)?.[1]
        if (!call) return
        // The bot's own picture is never asked for.
        assert.equal(query.get('shown'), 'true')
        reads.push(call)
        const body = pictures.get(call)
        return body ? { contentType: 'image/png', body } : [{ title: 'Not found' }, 404]
    })
    const { thread, text, push, capture, errors } = host
    const words = role => ({
        id: randomUUID(), threadId: thread.id, role, position: 1, runId: run, createdAt: '2026-12-22T12:00:00Z',
        authorUserId: host.user.userId, parts: [{ kind: 'text', text: 'Reply to the sample trail report.' }],
    })
    try {
        host.messages.push(words('user'))
        thread.activeRunId = run
        await page.goto(host.origin)
        if (host.narrow) await host.act(/^Sample scout/)
        await text('Working…').waitFor()
        await page.waitForFunction(name => window.sampleStreams?.[name], `/api/spaces/${host.space.id}/runs/${run}/events`)
        let seq = 0
        const send = (type, data) => push(`/runs/${run}/events`,
            `id: ${++seq}\ndata: ${JSON.stringify({ seq, runId: run, type, data: JSON.stringify(data) })}\n\n`)
        const start = async (toolName, args) => {
            const toolCallId = randomUUID()
            await send('tool.requested', { toolCallId, toolName, title: 'Sample title', arguments: JSON.stringify(args) })
            await send('tool.started', { toolCallId })
            return toolCallId
        }
        const end = toolCallId => send('tool.completed', { toolCallId, outcome: 'completed', isError: false })
        const shown = step => page.getByRole('img', { name: `Picture of the screen after this step: ${step}` })

        // The words come with the step. Its picture comes a moment after the step has ended.
        const click = await start('local.click', { window: '7', element: 'e4' })
        await text('Click').waitFor()
        assert.equal(await page.getByRole('img', { name: /^Picture of the screen/ }).count(), 0)
        await end(click)
        await page.waitForTimeout(500)
        pictures.set(click, await sample(page, 960, 600, 'Sample mail'))
        await shown('Click').waitFor()
        const box = await shown('Click').boundingBox()
        assert.ok(Math.abs(box.width / box.height - 1.6) < 0.02, JSON.stringify(box))
        assert.ok(box.x >= 0 && box.x + box.width <= size.width)
        await capture('live-screen-click')

        // The next step says its own words, never what is typed. The last picture stays until there is a new one.
        const typed = await start('local.type', { window: '7', text: 'hunter2' })
        await text('Type').waitFor()
        await shown('Click').waitFor()
        assert.equal(await page.getByText('hunter2').count(), 0)
        pictures.set(typed, await sample(page, 420, 900, 'Sample phone'))
        await end(typed)
        await shown('Type').waitFor()
        assert.equal(await shown('Click').count(), 0)
        const tall = await shown('Type').boundingBox()
        // A phone's picture leaves room for the conversation.
        assert.ok(tall.height <= 441, JSON.stringify(tall))
        await capture('live-screen-phone')

        // A plan shows its own progress while it runs, and stops asking when it has ended.
        const plan = await start('local.pilot', { window: '7', goal: 'Sample goal' })
        pictures.set(plan, await sample(page, 960, 600, 'Sample step 1'))
        const planned = shown('Work through a plan on the computer')
        await planned.waitFor()
        // Its words are in the line above, so they are not under the picture as well.
        assert.equal(await text('Work through a plan on the computer').count(), 1)
        const first = await source(planned)
        pictures.set(plan, await sample(page, 960, 600, 'Sample step 2'))
        await page.waitForFunction(([label, old]) => {
            const image = document.querySelector(`img[alt="${label}"]`)
            return image && image.src !== old
        }, ['Picture of the screen after this step: Work through a plan on the computer', first])
        await capture('live-screen-plan')
        // Its next step has no picture, for example at a password, and the one before does not stay.
        const last = pictures.get(plan)
        pictures.delete(plan)
        await planned.waitFor({ state: 'detached' })
        pictures.set(plan, last)
        await planned.waitFor()
        await end(plan)
        await page.waitForTimeout(400)
        const count = reads.length
        await page.waitForTimeout(1800)
        assert.equal(reads.length, count)

        // A plan without pictures, such as one on a computer that needs its update, is asked less and less often.
        const quiet = await start('local.pilot', { window: '7', goal: 'Sample goal' })
        await page.waitForTimeout(8000)
        const asked = reads.filter(call => call === quiet).length
        assert.ok(asked >= 2 && asked <= 3, String(asked))
        await end(quiet)

        // A step whose picture never comes, such as one at a password, does not keep an older one up.
        const hidden = await start('local.key', { window: '7', keys: ['ctrl', 's'] })
        await text('Press Ctrl+S').waitFor()
        await end(hidden)
        await page.getByRole('img', { name: /^Picture of the screen/ }).waitFor({ state: 'detached' })
        assert.equal(reads.filter(call => call === hidden).length, 5)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

/** A drawing of a window, so that no picture of a real screen is kept with the code. */
async function sample(page, width, height, title) {
    const url = await page.evaluate(([width, height, title]) => {
        const canvas = Object.assign(document.createElement('canvas'), { width, height })
        const draw = canvas.getContext('2d')
        const fill = (color, ...box) => { draw.fillStyle = color; draw.fillRect(...box) }
        fill('#f4f4f5', 0, 0, width, height)
        fill('#d4d4d8', 0, 0, width, 44)
        fill('#18181b', 0, 0, 0, 0)
        draw.font = '20px sans-serif'
        draw.fillText(title, 16, 29)
        for (let line = 0; line < 6; line++) fill('#e4e4e7', 24, 80 + line * 56, width - 48, 36)
        fill('#2858cd', width / 3, height / 2, 14, 22)
        fill('#2858cd', width / 3 + 14, height / 2 + 22, 170, 28)
        fill('#ffffff', 0, 0, 0, 0)
        draw.font = '15px sans-serif'
        draw.fillText('Sample scout: Click', width / 3 + 24, height / 2 + 41)
        return canvas.toDataURL('image/png')
    }, [width, height, title])
    return Buffer.from(url.split(',')[1], 'base64')
}

if (import.meta.main) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath() })
    try {
        await checkLiveScreen(browser)
        console.log('Live screen passed.')
    } finally {
        await browser.close()
    }
}
