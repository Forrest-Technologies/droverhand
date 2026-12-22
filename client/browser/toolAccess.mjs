// Normal Crew entry. Hold responses so the proof can inspect the in-flight decision.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkToolAccess(page, space, bot, { act, alternate, button, dialog, fit }) {
    const connectionId = randomUUID()
    const tools = ['Search notes', 'Read notes'].map((title, index) => ({
        toolId: randomUUID(), title, name: index ? 'notes.read' : 'notes.search',
        description: 'Looks in the notes server. '.repeat(20),
        source: 'connection', connectionId, connectionName: 'Notes', sensitivity: 'read',
        grant: 'off', ceiling: 'allow', ceilingBotName: null, state: 'available',
        alwaysAsks: false, needsReview: false, definitionHash: 'hash-now', reviewed: null, setup: null,
    }))
    const path = '**/api/spaces/' + space + '/bots/' + bot.id + '/tools**'
    const held = Promise.withResolvers()
    let reads = 0, writes = 0, edits = 0
    await page.route(path, async route => {
        const req = route.request()
        if (req.method() === 'GET') {
            if (++reads === 1) return route.fulfill({ json: {}, status: 503 })
            return route.fulfill({ json: tools })
        }
        assert.equal(req.method(), 'PUT')
        if (req.url().endsWith('/tools')) {
            if (++writes === 1) {
                await held.promise
                return route.fulfill({ json: {}, status: 409 })
            }
            assert.deepEqual(req.postDataJSON().grants, tools.map(({ toolId }) => ({ toolId, grant: 'allow' })))
            for (const tool of tools) tool.grant = 'allow'
            return route.fulfill({ json: tools })
        }
        assert.ok(req.url().endsWith('/tools/' + tools[0].toolId))
        assert.deepEqual(req.postDataJSON(), { grant: 'ask' })
        if (++edits === 1) return route.fulfill({ json: {}, status: 503 })
        tools[0].grant = 'ask'
        return route.fulfill({ json: tools[0] })
    })
    await act('Tools for ' + bot.name)
    await act('Try again')
    await act(/^Notes/)
    assert.equal(await button(/^Search notes/).count(), 0)
    await act('Allow')
    await fit('2 changes')
    await act('Show identifiers')
    await dialog.getByText('notes.read', { exact: true }).waitFor()
    await page.keyboard.press('Escape')
    await dialog.waitFor({ state: 'hidden' })
    assert.equal(writes, 0)
    await alternate('Allow')
    await act('Apply changes')
    await dialog.getByText('Waiting for the server…').waitFor()
    assert.equal(await button('Apply changes').isEnabled(), false)
    await page.keyboard.press('Escape')
    assert.ok(await dialog.isVisible())
    held.resolve()
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.includes('Couldn’t confirm the changes'))
    await act('Reload tools')
    await button('Allow').waitFor()
    await act('Allow')
    await act('Apply changes')
    await fit('Access saved for ' + bot.name + '.')
    await act('Advanced')
    await act(/^Search notes/)
    await act('Tool description')
    await page.getByText(/Looks in the notes/).waitFor()
    await act('Tool description')
    await act('Ask')
    await act('Back to group')
    await act('Keep editing')
    assert.equal(edits, 0)
    await act('Save tool access')
    await act('Reload tools')
    await fit('Access reloaded. Check the saved setting before making changes.')
    assert.equal(edits, 1)
    await alternate('Save tool access')
    await fit('Access saved as ask for ' + bot.name + '.')
    assert.equal(writes, 2)
    assert.equal(edits, 2)
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Search notes')
    await act(/^Search notes/)
    await act('Off')
    await act('Back to group')
    await alternate('Discard draft')
    await fit('All tools')
    assert.equal(edits, 2)
    await act('Back to tools')
    await act('Back to crew')
    await page.unroute(path)
}
