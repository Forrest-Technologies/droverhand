// Runs proof on the sample server. The calls have real-shaped ids so the
// shared transport validates them, including the call and root used for activity.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkWaitingRuns(page) {
    const run = { id: randomUUID(), botId: randomUUID(), threadId: randomUUID(), status: 'waiting', attempt: 1 }
    run.rootRunId = run.id
    const calls = ['secret', 'takeover'].map((kind) => ({
        id: randomUUID(), runId: run.id, rootRunId: run.id, threadId: run.threadId,
        botId: run.botId, botName: 'Sample waiting bot', kind,
        toolName: kind === 'secret' ? 'computer.ask_secret' : 'computer.handover',
        arguments: JSON.stringify({ reason: 'Finish the sample sign-in.' }),
    }))
    const entry = randomUUID()
    calls.push({
        ...calls[0], id: randomUUID(), kind: 'approval', toolName: 'plan.update',
        toolTitle: 'Update the game plan', since: new Date(Date.now() - 300_000).toISOString(),
        arguments: JSON.stringify({ operation: 'change', list: 'loops', entry_id: entry,
            text: 'Finish the sample teacher’s notes.', due: '0001-01-01T00:00:00Z' }),
    })
    const png = await page.evaluate(() => {
        const canvas = document.createElement('canvas')
        canvas.width = 1024
        canvas.height = 768
        const context = canvas.getContext('2d')
        context.font = '32px sans-serif'
        context.fillText('Sample sign-in', 400, 330)
        context.strokeRect(300, 350, 424, 68)
        return canvas.toDataURL().split(',')[1]
    })
    const secret = randomUUID()
    const sandbox = '/bots/' + run.botId + '/sandbox'
    const tool = '/tool-calls/' + calls[1].id
    let sends = 0, checks = 0, takeovers = 0, inputs = 0, answer
    const wakes = []
    await page.route('**/api/spaces/*/**', async (route) => {
        const request = route.request()
        const url = new URL(request.url())
        const path = url.pathname
        const reply = (json) => route.fulfill({ json })
        if (path.endsWith('/runs')) return reply({ runs: [] })
        if (path.endsWith('/runs/waiting')) return reply({ calls: answer ? [] : calls })
        if (path.endsWith(sandbox + '/secret-input/card')) {
            return reply({
                toolCallId: calls[0].id, label: 'Sample code', windowTitle: 'Sample sign-in',
                origin: 'https://sample.example.test', x: 30, y: 40, submit: true,
                width: 1024, height: 768, screenshot: png,
            })
        }
        if (path.endsWith(sandbox + '/secret-input')) {
            const body = request.postDataJSON()
            assert.ok(body.value === secret && body.toolCallId === calls[0].id)
            assert.deepEqual([body.x, body.y], [512, 384])
            sends++
            return route.fulfill({ status: 204 })
        }
        if (path.endsWith('/threads/' + run.threadId + '/tool-events')) {
            assert.equal(url.searchParams.get('runs'), run.id)
            if (++checks === 1) return reply([])
            const data = { toolCallId: calls[0].id, toolName: calls[0].toolName }
            return reply([
                { runId: run.id, seq: 1, type: 'tool.requested', data },
                { runId: run.id, seq: 2, type: 'tool.completed',
                    data: { ...data, outcome: 'completed', isError: false, preview: '{"typed":false}' } },
            ])
        }
        if (path.endsWith(sandbox)) {
            return reply({ available: true, desktop: true, desktopOffered: true, hasSandbox: true,
                botWorking: false, state: wakes.length ? 'running' : 'paused', hold: null })
        }
        if (path.endsWith(tool + '/takeover')) {
            takeovers++
            return reply(run)
        }
        if (path.endsWith(sandbox + '/screen')) {
            wakes.push(url.searchParams.get('wake'))
            return route.fulfill({ contentType: 'image/png', body: Buffer.from(png, 'base64') })
        }
        if (path.endsWith(sandbox + '/input')) {
            inputs++
            const body = request.postDataJSON()
            assert.ok(body.kind === 'type' && body.text === secret)
            // A proxy returning JSON with 200 instead of 204 leaves delivery uncertain.
            return reply({ title: secret })
        }
        if (path.endsWith(tool + '/handback')) {
            answer = request.postDataJSON()
            return reply(run)
        }
        return route.continue()
    })

    const button = (name) => page.getByRole('button', { name, exact: typeof name === 'string' })
    await page.setViewportSize({ width: 1280, height: 800 })
    await button('Runs').click()
    await button('Waiting for me').press('Enter')
    await button(/Sample waiting bot, Approval/).click()
    await page.getByText(/Waiting since .*\d+:\d{2} [AP]M \(5 minutes ago\)/).waitFor()
    await page.getByText('Update an entry in Open loops').waitFor()
    await page.getByText('Finish the sample teacher’s notes.', { exact: true }).waitFor()
    assert.ok(!(await page.locator('body').innerText()).includes(entry))
    assert.equal(await page.getByText('Due date', { exact: true }).count(), 0)
    await button('Show technical details').press('Enter')
    await page.getByText(calls[2].arguments, { exact: true }).waitFor()
    await button('Back to waiting').click()
    await button(/Sample waiting bot, Secret/).click()
    const field = page.getByLabel('Secret value')
    await field.waitFor()
    assert.equal(await field.getAttribute('type'), 'password')
    await button('Choose a point on the sandbox screen').click()
    await field.fill(secret)
    await button('Type and press Enter').press('Enter')
    await button('Check result').waitFor()
    assert.equal(await field.count(), 0)
    await button('Check result').click()
    await page.getByText(/sandbox couldn’t confirm typing/).waitFor()
    assert.equal(sends, 1)
    await button('Back to waiting').click()
    await button(/Sample waiting bot, Takeover/).press('Enter')
    await button('Take over and resume').waitFor()
    assert.deepEqual(wakes, [])
    await button('Take over and resume').click()
    const text = page.getByLabel('Text for the sandbox')
    await text.fill(secret)
    await button('Type text').press('Enter')
    await button('Check sandbox').waitFor()
    assert.equal(await text.count(), 0)
    assert.equal(await button('Choose a point on the sandbox screen').count(), 0)
    assert.ok(!(await page.locator('body').innerText()).includes(secret))
    await button('Check sandbox').click()
    await button('Refresh screen').press('Enter')
    await page.getByText(/Viewing the screen/).waitFor()
    assert.equal(await text.count(), 0)
    await button('Take control').press('Enter')
    await text.waitFor()
    assert.ok((await text.inputValue()) === '')
    assert.deepEqual(wakes, ['true', 'false'])
    assert.equal(takeovers, 1)
    assert.equal(inputs, 1)
    await button('I couldn’t do it').click()
    await page.getByLabel('Optional note for the bot').fill('Sample code expired')
    await button('Send and hand back').press('Enter')
    await page.getByText('Nothing is waiting for you.').waitFor()
    assert.deepEqual(answer, { done: false, note: 'Sample code expired' })
    await button('Close runs').click()
}
