// Exercise discovery, multi-bot drafts and recovery through the normal Connections entry.
import { openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkConnectionAccess(context, origin, checkLayouts) {
    const page = await context.newPage()
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror', e => errors.push(e))
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const field = name => page.getByLabel(name, { exact: true })
    const text = value => page.getByText(value, { exact: true })
    const id = randomUUID()
    const server = {
        id, name: 'Sample field notes', url: 'https://notes.example.test/mcp', authKind: 'none',
        trust: 'untrusted', protocolMode: 'automatic', status: 'ready', lastListedAt: new Date().toISOString(),
    }
    const bots = ['Archivist', 'Courier', 'Field researcher with a very long display name', 'Planner', 'Scout', 'Writer']
        .map(name => ({ id: randomUUID(), name, handle: name.split(' ')[0].toLowerCase(), status: 'ready', model: 'sample' }))
    const tools = ['Find a note', 'Save a note', 'Archive a note'].map((title, index) => ({
        id: randomUUID(), connectionId: id, name: 'notes.' + title.split(' ')[0].toLowerCase(), title,
        description: 'Sample tool', sensitivity: 'write', state: index === 2 ? 'missing' : 'available',
        needsReview: false, definitionHash: randomUUID(),
    }))
    const grants = bots.map((_, i) => tools.map((t, j) => ({
        ...t, toolId: t.id, source: 'connection', connectionName: server.name, ceiling: 'allow',
        alwaysAsks: j === 1, grant: j === 2 ? 'ask' : i === 2 && !j ? 'allow' : 'off',
    })))
    let creates = 0, reads = 0, settings = 0, fail = true
    const writes = []
    const held = Promise.withResolvers()
    const loading = Promise.withResolvers()
    await page.route('**/model-connections', route => route.fulfill({ json: [] }))
    await page.route('**/tool-connections**', route => {
        const req = route.request()
        if (req.method() === 'GET') return route.fulfill({ json: req.url().endsWith('/tools') ? tools : creates ? [server] : [] })
        if (req.method() === 'PUT') {
            settings++
            Object.assign(server, req.postDataJSON())
            return route.fulfill({ json: server })
        }
        assert.equal(req.method(), 'POST')
        creates++
        return route.fulfill({ status: 201, json: { connection: server, tools, problem: null } })
    })
    await page.goto(origin)
    await openMore(page)
    await button('Connections').click()
    await button('Tools').press('Enter')
    await page.route('**/bots', route => route.fulfill({ json: bots }))
    await page.route('**/bots/*/tools', async route => {
        const req = route.request()
        const index = bots.findIndex(bot => req.url().endsWith('/' + bot.id + '/tools'))
        const entries = grants[index]
        if (req.method() === 'GET') {
            reads++
            if (reads <= 2) await loading.promise
            return route.fulfill({ json: entries })
        }
        assert.equal(req.method(), 'PUT')
        const batch = req.postDataJSON().grants
        writes.push([index, batch])
        if (index === 1 && fail) {
            fail = false
            await held.promise
            return route.fulfill({ status: 503, json: {} })
        }
        return route.fulfill({ json: batch.map(change => Object.assign(entries.find(t => t.id === change.toolId), change)) })
    })
    await page.setViewportSize({ width: 360, height: 800 })
    await button('Add tool server').click()
    await field('Connection name').fill(server.name)
    await field('MCP server address').fill(server.url)
    await button('Archivist, archivist, Off').press('Space')
    await button('Courier, courier, Off').click()
    assert.equal(reads, 0)
    await checkLayouts(page, text('Bot access'))
    await button('Save and discover tools').press('Enter')
    await checkLayouts(page, text('Loading…').first())
    assert.equal(reads, 2)
    loading.resolve()
    await button('Advanced for Planner, planner').waitFor()
    assert.equal(reads, 4)
    assert.equal(writes.length, 0)
    assert.equal(await button('notes.find, Ask').count(), 0)
    const off = button('Archivist, archivist, Off')
    await off.focus()
    await checkLayouts(page, text('2 bots — 4 changes to Ask'))
    await page.waitForFunction(({ ask, advanced, refresh }) => {
        const choice = ask.getBoundingClientRect()
        const detail = advanced.getBoundingClientRect()
        const server = refresh.getBoundingClientRect()
        return choice.right <= detail.left && detail.right < server.left &&
            Math.abs(choice.top - detail.top) < 1 && choice.height >= 44
    }, {
        ask: await button('Archivist, archivist, Ask').elementHandle(),
        advanced: await button('Advanced for Archivist, archivist').elementHandle(),
        refresh: await button('Refresh tools').elementHandle(),
    })
    assert.ok(await off.evaluate(node => node === document.activeElement))
    await button('All connections').click()
    await button('Keep editing').press('Space')
    await page.setViewportSize({ width: 360, height: 800 })
    await page.emulateMedia({ colorScheme: 'light' })
    await button('Save bot access').click()
    await button('Saving…').waitFor()
    assert.equal(await button('Saving…').isEnabled(), false)
    await page.emulateMedia({ colorScheme: 'dark' })
    held.resolve()
    await checkLayouts(page, text('Couldn’t confirm access for Courier. Check saved access before trying again.'))
    await button('Save bot access').press('Enter')
    await text('Bot access saved.').waitFor()
    const expected = tools.slice(0, 2).map(t => ({ toolId: t.id, grant: 'ask' }))
    assert.deepEqual(writes, [[0, expected], [1, expected], [1, expected]])
    assert.equal(creates, 1)
    await button('Edit connection').press('Enter')
    await button('Protocol, Session only').click()
    await button('Save changes').click()
    await text('Connection settings saved.').waitFor()
    assert.equal(writes.length, 3)
    await page.setViewportSize({ width: 360, height: 800 })
    await button('Edit connection').click()
    await button('Archivist, archivist, Off').press('Space')
    await button('Save changes').press('Enter')
    await text('Bot access saved.').waitFor()
    assert.equal(settings, 1)
    assert.deepEqual(writes.at(-1), [0, expected.map(t => ({ ...t, grant: 'off' }))])
    await text('Custom').waitFor()
    await button(/^Advanced for Field researcher/).press('Enter')
    await checkLayouts(page, text('This tool always needs approval.'))
    assert.equal(await button('notes.save, Allow').isEnabled(), false)
    await page.emulateMedia({ colorScheme: 'light' })
    await button('notes.save, Ask').click()
    await button('Save bot access').click()
    await text('Bot access saved.').waitFor()
    assert.deepEqual(writes.at(-1), [2, [expected[1]]])
    assert.equal(grants[2][0].grant, 'allow')
    await page.emulateMedia({ colorScheme: 'dark' })
    await field('Find a bot').fill('no match')
    await text('No matching bots. Try another name.').waitFor()
    await field('Find a bot').fill('Scout')
    await button('Scout, scout, Ask').click()
    await field('Find a bot').fill('')
    await text('Also selected for changes — Scout').waitFor()
    await button('Reset').click()
    await button('Archivist, archivist, Off').waitFor()
    await button('Archivist, archivist, Allow').press('Enter')
    await checkLayouts(page, text('1 bot — 1 change to Ask, 1 change to Allow'))
    assert.equal(writes.length, 5)
    await button('Save bot access').click()
    await text('Bot access saved.').waitFor()
    assert.deepEqual(writes.at(-1), [0, [{ ...expected[0], grant: 'allow' }, expected[1]]])
    await button('All connections').click()
    await page.emulateMedia({ colorScheme: 'dark' })
    await page.route('**/bots', route => route.fulfill({ json: [] }))
    await button(server.name).press('Enter')
    await checkLayouts(page, text('Add a bot in Crew to give it access.'))
    assert.deepEqual(errors, [])
    await page.close()
}
