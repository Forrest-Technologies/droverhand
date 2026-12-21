// Labeled, offline Settings fixture. Run sequentially in the browser proof's sample session.
import { reloadScreen } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkSpaceRules(context, origin, checkLayouts) {
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', (error) => errors.push(error))
    const button = (name) => page.getByRole('button', { name, exact: true })
    const text = (name) => page.getByText(name, { exact: true })
    const field = page.getByLabel('Rule name', { exact: true })
    const entry = button('Rules for all bots')
    const locked = page.getByRole('switch', { name: 'Locked' })
    const options = { writtenPatterns: false, sentenceRules: 'turned_off' }
    const judgment = { kind: 'judged', statement: 'Sample check for an outside recipient.', minConfidence: 0.875 }
    const name = 'Sample-' + 'recipient'.repeat(10)
    const rules = []
    const writes = []
    const guarded = () => page.evaluate(() => !window.dispatchEvent(new Event('beforeunload', { cancelable: true })))
    const loading = Promise.withResolvers()
    const saving = Promise.withResolvers()
    let reads = 0
    let refusal = 0
    let role = 'owner'
    await page.route('**/api/session', async (route) => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = role
        await route.fulfill({ json: session })
    })
    await page.route('**/rules**', async (route) => {
        const request = route.request()
        const path = new URL(request.url()).pathname
        const base = '/api/spaces/space-sample-1844/rules'
        const reply = (json, status = 200) => route.fulfill({ json, status })
        if (path === base + '/options') return reply(options)
        if (request.method() === 'GET' && path === base) {
            if (++reads === 1) {
                await loading.promise
                return reply({ title: 'Sample internal detail' }, 503)
            }
            return reply(rules)
        }
        const method = request.method()
        const body = request.postDataJSON()
        writes.push({ method, body })
        if (refusal) return reply({ title: 'Sample internal detail' }, refusal)
        if (method === 'POST' && path === base) {
            await saving.promise
            const item = { ...body, id: randomUUID(), botId: null, allBots: true, offFor: [], position: rules.length }
            rules.push(item)
            return reply(item, 201)
        }
        const index = rules.findIndex((item) => path === base + '/' + item.id)
        assert.ok(index >= 0, path)
        if (method === 'DELETE') {
            rules.splice(index, 1)
            return route.fulfill({ status: 204 })
        }
        assert.equal(method, 'PUT')
        const item = rules[index]
        Object.assign(item, body)
        if (item.locked) item.offFor = []
        return reply(item)
    })

    await page.goto(origin)
    await button('Settings').click()
    await entry.press('Enter')
    await checkLayouts(page, text('Loading rules…'))
    loading.resolve()
    await button('Try again').waitFor()
    await checkLayouts(page, page.getByRole('alert').getByText(/Couldn’t load/))
    assert.ok(!(await page.locator('body').innerText()).includes('Sample internal detail'))
    await button('Try again').press('Space')
    await checkLayouts(page, text('No rules apply across this space yet.'))
    await button('Build your own').click()
    await field.fill('Sample review')
    await button('Add condition').press('Enter')
    await button('Condition, Tool access').waitFor()
    assert.equal(await button('Condition, Tool name').count(), 0)
    assert.equal(await button('Condition, Input outside a list').count(), 0)
    await button('Condition, Tool access').click()
    await page.keyboard.press('Escape')
    await button('Keep editing').press('Space')
    assert.equal(await field.inputValue(), 'Sample review')
    assert.equal(await guarded(), true)
    await button('Review rule').click()
    await button('Cancel').focus()
    await page.keyboard.press('Tab')
    assert.ok(await button('Create rule').evaluate((node) => node === document.activeElement))
    const posted = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/rules'))
    await page.keyboard.press('Enter')
    await posted
    await text('Waiting for the server…').waitFor()
    await page.keyboard.press('Escape')
    assert.equal(writes.length, 1)
    saving.resolve()
    await button('Edit Sample review').waitFor()
    assert.equal(await guarded(), false)
    assert.equal(writes[0].body.locked, false)
    assert.deepEqual(writes[0].body.conditions, [{ kind: 'tool_kind', toolKinds: ['write', 'critical'] }])
    rules.push({
        ...rules[0], id: randomUUID(), name, position: 1, conditions: [judgment], offFor: [randomUUID()],
    })
    await button('Reload rules').click()
    await checkLayouts(page, text(name))
    await page.setViewportSize({ width: 360, height: 800 })
    await button('Edit ' + name).press('Enter')
    await text('This saved judgment stays unchanged.').waitFor()
    assert.equal(await button('Try this draft').count(), 0)
    await locked.press('Space')
    await page.getByText(/Locking clears exceptions for 1 bot\./).waitFor()
    await checkLayouts(page, field)
    await button('Review rule').click()
    await page.getByRole('dialog', { name: 'Save changes for all bots?' }).getByText(/1 bot\./).waitFor()
    rules[1].offFor.push(randomUUID())
    await button('Save rule').click()
    await text('Latest version').waitFor()
    assert.equal(writes.length, 1)
    await text('Your draft').waitFor()
    await checkLayouts(page, text('Latest version'))
    assert.equal(await button('Review rule').count(), 0)
    await button('Discard and reload').click()
    await button('Discard draft').press('Enter')
    await button('Edit ' + name).click()
    await locked.click()
    await page.getByText(/Locking clears exceptions for 2 bots\./).waitFor()
    await page.getByRole('switch', { name: 'Enabled' }).press('Space')
    await field.fill('Sample revised')
    await button('Review rule').press('Enter')
    refusal = 400
    await button('Save rule').press('Enter')
    await page.getByText(/The server refused the change/).waitFor()
    assert.equal(await field.inputValue(), 'Sample revised')
    refusal = 0
    await button('Review rule').click()
    await button('Save rule').click()
    await button('Edit Sample revised').waitFor()
    assert.deepEqual(writes.at(-1), {
        method: 'PUT',
        body: {
            name: 'Sample revised', conditions: [judgment], enabled: false, locked: true, position: 1,
            checkpoint: 'before_tool', effect: 'ask',
        },
    })
    await button('Remove Sample revised').click()
    await button('Cancel').press('Enter')
    assert.equal(writes.length, 3)
    await button('Remove Sample revised').press('Enter')
    await button('Confirm removal').click()
    await text('Rule removed.').waitFor()
    assert.equal(writes.at(-1).method, 'DELETE')
    assert.equal(rules.length, 1)
    await button('Recreate removed rule').click()
    await button('Review rule').press('Space')
    await button('Create rule').click()
    await button('Edit Sample revised').waitFor()
    assert.deepEqual(writes.at(-1), { method: 'POST', body: writes[2].body })
    await button('Remove Sample revised').click()
    rules.pop()
    await button('Confirm removal').press('Enter')
    await text('That rule or space is no longer available.').waitFor()
    await button('Edit Sample review').waitFor()
    assert.equal(writes.length, 5)
    await button('Close rules').press('Space')
    await entry.waitFor()
    assert.ok(await entry.evaluate((node) => node === document.activeElement))
    role = 'admin'
    await reloadScreen(page, origin, '/settings')
    await button('Settings').press('Enter')
    await entry.click()
    await button('Add rule').press('Space')
    assert.equal(await button('Draft from sentence').count(), 0)
    await button('Quiet hours').press('Enter')
    await button('Cancel edit').click()
    await button('Discard draft').click()
    await page.keyboard.press('Escape')
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    const count = reads
    role = 'member'
    await reloadScreen(page, origin, '/settings')
    await button('Settings').click()
    await button('Shared instructions').waitFor()
    assert.equal(await entry.count(), 0)
    assert.equal(reads, count)
    assert.deepEqual(errors, [])
    await page.close()
}
